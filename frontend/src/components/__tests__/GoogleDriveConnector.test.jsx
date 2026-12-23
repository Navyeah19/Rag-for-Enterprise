import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { Toaster } from 'react-hot-toast';
import GoogleDriveConnector from '../GoogleDriveConnector';

const api = vi.hoisted(() => ({
  API_URL: 'http://127.0.0.1:8000',
  createConversation: vi.fn(),
  disconnectGoogleDrive: vi.fn(),
  getGoogleDriveAccount: vi.fn(),
  getGoogleDriveConnection: vi.fn(),
  getGoogleDriveImportJob: vi.fn(),
  importGoogleDriveToConversation: vi.fn(),
  listGoogleDriveFiles: vi.fn(),
  startGoogleDriveOAuth: vi.fn(),
}));

vi.mock('../../services/api', () => api);

const folder = { id: 'folder-1', name: 'Project Files', mimeType: 'application/vnd.google-apps.folder' };
const pdf = { id: 'file-1', name: 'policy.pdf', mimeType: 'application/pdf', size: '2048' };
const python = { id: 'file-2', name: 'service.py', mimeType: 'text/x-python', size: '512' };
const archive = { id: 'file-3', name: 'repo.zip', mimeType: 'application/zip', size: '4096' };
const unsupported = { id: 'file-4', name: 'drawing.exb', mimeType: 'application/octet-stream', size: '10' };

const makePopup = () => ({
  closed: false,
  location: { href: '' },
  focus: vi.fn(),
  close: vi.fn(),
});

const importResult = (overrides = {}) => ({
  conversation_id: 'conv-1',
  status: 'success',
  imported_count: 1,
  failed_count: 0,
  skipped_count: 0,
  imported_files: [{ filename: 'policy.pdf', size: 2048, chunks_indexed: 4, message: 'Indexed' }],
  failed_files: [],
  skipped_files: [],
  ...overrides,
});

const connectDrive = (files = [folder, pdf, python, archive, unsupported]) => {
  api.getGoogleDriveConnection.mockResolvedValue({ workspace: 'upload', connected: true, status: 'connected' });
  api.listGoogleDriveFiles.mockResolvedValue({ files, next_page_token: null });
};

const renderPanel = (props = {}) =>
  render(
    <>
      <GoogleDriveConnector {...props} />
      <Toaster />
    </>
  );

const dispatchDriveMessage = async (data, origin = window.location.origin) => {
  await act(async () => {
    window.dispatchEvent(new MessageEvent('message', { data, origin }));
  });
};

describe('GoogleDriveConnector', () => {
  beforeEach(() => {
    vi.resetAllMocks();
    vi.stubGlobal('open', vi.fn(() => makePopup()));
    api.createConversation.mockResolvedValue({ id: 'conv-default', workspace: 'upload' });
    api.disconnectGoogleDrive.mockResolvedValue({ disconnected: true, workspace: 'upload' });
    api.getGoogleDriveAccount.mockResolvedValue({ name: 'Ada Lovelace', email: 'ada@example.com' });
    api.getGoogleDriveConnection.mockResolvedValue({ workspace: 'upload', connected: false, status: 'not_connected' });
    api.getGoogleDriveImportJob.mockResolvedValue({ status: 'success', imported_count: 0, failed_count: 0 });
    api.importGoogleDriveToConversation.mockResolvedValue(importResult({ imported_count: 0 }));
    api.listGoogleDriveFiles.mockResolvedValue({ files: [], next_page_token: null });
    api.startGoogleDriveOAuth.mockResolvedValue({
      authorization_url: 'https://accounts.google.com/o/oauth2/v2/auth?state=abc',
      state: 'state-default',
    });
  });

  afterEach(() => {
    vi.unstubAllGlobals();
    window.history.replaceState({}, '', '/');
  });

  it('shows a not-connected state with a connect action and never asks for secrets', async () => {
    renderPanel();

    expect(await screen.findByText('Google Drive')).toBeInTheDocument();
    expect(screen.getByText('Not connected')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /connect google drive/i })).toBeInTheDocument();
    expect(screen.queryByLabelText(/client secret/i)).not.toBeInTheDocument();
    expect(screen.queryByPlaceholderText(/client id/i)).not.toBeInTheDocument();
  });

  it('opens the popup inside the click gesture before the OAuth URL resolves', async () => {
    let resolveOAuth;
    api.startGoogleDriveOAuth.mockImplementation(
      () => new Promise((resolve) => {
        resolveOAuth = resolve;
      })
    );
    const popup = makePopup();
    window.open.mockReturnValue(popup);
    const user = userEvent.setup();

    renderPanel();
    await user.click(await screen.findByRole('button', { name: /connect google drive/i }));

    expect(window.open).toHaveBeenCalledWith(
      '',
      'querya-google-drive-oauth',
      expect.stringContaining('popup=yes')
    );
    expect(popup.location.href).toBe('');
    expect(api.startGoogleDriveOAuth).toHaveBeenCalledWith('upload', { returnPath: '/?tab=connectors' });

    await act(async () => {
      resolveOAuth({
        authorization_url: 'https://accounts.google.com/o/oauth2/v2/auth?state=abc',
        state: 'state-abc',
      });
    });

    expect(popup.location.href).toBe('https://accounts.google.com/o/oauth2/v2/auth?state=abc');
    expect(popup.focus).toHaveBeenCalled();
  });

  it('explains missing server-side OAuth configuration and closes the popup', async () => {
    const popup = makePopup();
    window.open.mockReturnValue(popup);
    api.startGoogleDriveOAuth.mockRejectedValue(
      new Error('Google Drive OAuth is not configured. Set GOOGLE_DRIVE_CLIENT_ID and GOOGLE_DRIVE_CLIENT_SECRET.')
    );
    const user = userEvent.setup();

    renderPanel();
    await user.click(await screen.findByRole('button', { name: /connect google drive/i }));

    expect((await screen.findAllByText(/OAuth is not configured/i)).length).toBeGreaterThan(0);
    expect(screen.getByText('Connection failed')).toBeInTheDocument();
    expect(popup.close).toHaveBeenCalled();
  });

  it('reports a blocked popup and offers the same-tab fallback', async () => {
    window.open.mockReturnValue(null);
    const user = userEvent.setup();

    renderPanel();
    await user.click(await screen.findByRole('button', { name: /connect google drive/i }));

    expect((await screen.findAllByText(/popup was blocked/i)).length).toBeGreaterThan(0);
    expect(screen.getByRole('button', { name: /continue in this tab/i })).toBeInTheDocument();
  });

  it('surfaces a failure reported by the OAuth popup', async () => {
    connectDrive();
    renderPanel();
    await screen.findByRole('button', { name: /refresh files/i });

    await dispatchDriveMessage({ type: 'querya:google-drive-oauth', ok: false, message: 'Consent was denied.' });

    expect((await screen.findAllByText('Consent was denied.')).length).toBeGreaterThan(0);
    expect(screen.getByText('Connection failed')).toBeInTheDocument();
  });

  it('accepts a matching OAuth result from the popup and loads the folder', async () => {
    const popup = makePopup();
    window.open.mockReturnValue(popup);
    api.startGoogleDriveOAuth.mockResolvedValue({
      authorization_url: 'https://accounts.google.com/auth?state=state-ok',
      state: 'state-ok',
    });
    api.getGoogleDriveConnection.mockResolvedValue({ connected: false, status: 'not_connected' });
    api.listGoogleDriveFiles.mockResolvedValue({ files: [pdf], next_page_token: null });
    const user = userEvent.setup();

    renderPanel();
    await user.click(await screen.findByRole('button', { name: /connect google drive/i }));
    await waitFor(() => expect(api.startGoogleDriveOAuth).toHaveBeenCalled());

    await dispatchDriveMessage({
      type: 'querya:google-drive-oauth',
      ok: true,
      state: 'state-ok',
      message: 'Google Drive connected.',
    });

    expect(await screen.findByText('policy.pdf')).toBeInTheDocument();
    expect(api.listGoogleDriveFiles).toHaveBeenCalledWith({ workspace: 'upload', parentId: 'root', pageToken: null });
  });

  it('ignores messages from unauthorized external origins', async () => {
    connectDrive();
    renderPanel();
    await screen.findByRole('button', { name: /refresh files/i });

    await dispatchDriveMessage(
      { type: 'querya:google-drive-oauth', ok: false, message: 'Attacker spoofed error.' },
      'https://evil.attacker.com'
    );

    expect(screen.queryByText('Attacker spoofed error.')).not.toBeInTheDocument();
  });

  it('ignores a popup result whose OAuth state does not match', async () => {
    const popup = makePopup();
    window.open.mockReturnValue(popup);
    api.startGoogleDriveOAuth.mockResolvedValue({
      authorization_url: 'https://accounts.google.com/auth?state=expected',
      state: 'expected',
    });
    const user = userEvent.setup();

    renderPanel();
    await user.click(await screen.findByRole('button', { name: /connect google drive/i }));
    await waitFor(() => expect(api.startGoogleDriveOAuth).toHaveBeenCalled());

    await dispatchDriveMessage({
      type: 'querya:google-drive-oauth',
      ok: true,
      state: 'attacker-supplied',
      message: 'Google Drive connected.',
    });

    expect(screen.queryByText('Google Drive connected.')).not.toBeInTheDocument();
    expect(api.listGoogleDriveFiles).not.toHaveBeenCalled();
  });

  it('applies the same-tab OAuth fallback outcome and cleans the URL', async () => {
    window.history.replaceState(
      {},
      '',
      '/admin?tab=connectors&google_drive=connected&google_drive_message=Connected%20via%20redirect'
    );
    connectDrive([pdf]);

    renderPanel();

    expect(await screen.findByText('Connected via redirect')).toBeInTheDocument();
    expect(window.location.search).toBe('?tab=connectors');
    expect(await screen.findByText('policy.pdf')).toBeInTheDocument();
  });

  it('reports a failed same-tab OAuth fallback', async () => {
    window.history.replaceState(
      {},
      '',
      '/admin?tab=connectors&google_drive=error&google_drive_message=Consent%20was%20denied'
    );
    api.getGoogleDriveConnection.mockResolvedValue({ connected: false, status: 'not_connected' });

    renderPanel();

    expect((await screen.findAllByText('Consent was denied')).length).toBeGreaterThan(0);
    expect(screen.getByText('Connection failed')).toBeInTheDocument();
    expect(window.location.search).toBe('?tab=connectors');
  });

  it('shows the connected Google account', async () => {
    connectDrive();
    renderPanel();

    expect(await screen.findByText(/Signed in as Ada Lovelace · ada@example.com/)).toBeInTheDocument();
  });

  it('loads and lists the Drive folder once connected', async () => {
    connectDrive();
    renderPanel();

    expect(await screen.findByText('policy.pdf')).toBeInTheDocument();
    expect(api.listGoogleDriveFiles).toHaveBeenCalledWith({ workspace: 'upload', parentId: 'root', pageToken: null });
    expect(screen.getByText('My Drive')).toBeInTheDocument();
  });

  it('marks unsupported files as not importable', async () => {
    connectDrive();
    renderPanel();

    await screen.findByText('policy.pdf');
    expect(screen.getByText(/unsupported for import/i)).toBeInTheDocument();
    expect(screen.getByRole('checkbox', { name: /drawing\.exb/i })).toBeDisabled();
    expect(screen.getByRole('checkbox', { name: /policy\.pdf/i })).toBeEnabled();
  });

  it('browses into a folder and back through the breadcrumb', async () => {
    connectDrive();
    const user = userEvent.setup();
    renderPanel();
    await screen.findByText('policy.pdf');

    api.listGoogleDriveFiles.mockResolvedValue({ files: [archive], next_page_token: null });
    await user.click(screen.getByRole('button', { name: /project files/i }));

    await waitFor(() =>
      expect(api.listGoogleDriveFiles).toHaveBeenLastCalledWith({ workspace: 'upload', parentId: 'folder-1', pageToken: null })
    );
    expect(screen.queryByText('policy.pdf')).not.toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /^my drive$/i }));
    await waitFor(() =>
      expect(api.listGoogleDriveFiles).toHaveBeenLastCalledWith({ workspace: 'upload', parentId: 'root', pageToken: null })
    );
  });

  it('requests the next page when Drive reports more items', async () => {
    api.getGoogleDriveConnection.mockResolvedValue({ workspace: 'upload', connected: true, status: 'connected' });
    api.listGoogleDriveFiles.mockImplementation(({ pageToken = null } = {}) =>
      Promise.resolve(
        pageToken === 'page-2'
          ? { files: [archive], next_page_token: null }
          : { files: [pdf], next_page_token: 'page-2' }
      )
    );
    const user = userEvent.setup();

    renderPanel();
    await user.click(await screen.findByRole('button', { name: /load more/i }));

    await waitFor(() => expect(screen.getByText('repo.zip')).toBeInTheDocument());
    expect(api.listGoogleDriveFiles.mock.calls.some(([args]) => args?.pageToken === 'page-2')).toBe(true);
  });

  it('creates an upload conversation and imports the selected supported files', async () => {
    connectDrive();
    api.createConversation.mockResolvedValue({ id: 'conv-new', workspace: 'upload' });
    api.importGoogleDriveToConversation.mockResolvedValue(
      importResult({
        conversation_id: 'conv-new',
        imported_count: 2,
        imported_files: [
          { filename: 'policy.pdf', size: 2048, chunks_indexed: 4, message: 'Indexed' },
          { filename: 'service.py', size: 512, chunks_indexed: 2, message: 'Indexed' },
        ],
      })
    );
    const onImported = vi.fn();
    const user = userEvent.setup();

    renderPanel({ onImported });
    await user.click(await screen.findByRole('button', { name: /policy\.pdf/i }));
    await user.click(screen.getByRole('button', { name: /service\.py/i }));
    expect(screen.getByText('2 items selected · 2.5 KB')).toBeInTheDocument();

    const importButton = screen.getByRole('button', { name: /import and open chat/i });
    expect(importButton).toBeEnabled();
    await user.click(importButton);

    await waitFor(() => expect(onImported).toHaveBeenCalledTimes(1));
    expect(api.createConversation).toHaveBeenCalledWith('upload', 'Google Drive import');
    expect(api.importGoogleDriveToConversation).toHaveBeenCalledWith('conv-new', [
      { id: 'file-1', name: 'policy.pdf', mimeType: 'application/pdf', size: '2048' },
      { id: 'file-2', name: 'service.py', mimeType: 'text/x-python', size: '512' },
    ]);
    expect(onImported).toHaveBeenCalledWith({ conversationId: 'conv-new', result: expect.objectContaining({ imported_count: 2 }) });
  });

  it('removes individual selections and recalculates the total size', async () => {
    connectDrive();
    const user = userEvent.setup();
    renderPanel();

    await user.click(await screen.findByRole('button', { name: /policy\.pdf/i }));
    await user.click(screen.getByRole('button', { name: /service\.py/i }));
    expect(screen.getByText('2 items selected · 2.5 KB')).toBeInTheDocument();

    await user.click(screen.getByRole('button', { name: /remove policy\.pdf/i }));

    expect(screen.getByText('1 item selected · 512 B')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /remove policy\.pdf/i })).not.toBeInTheDocument();
  });

  it('imports ZIP archives and reuses the conversation it already created', async () => {
    connectDrive();
    api.createConversation.mockResolvedValue({ id: 'conv-reuse', workspace: 'upload' });
    api.importGoogleDriveToConversation.mockResolvedValue({ conversation_id: 'conv-reuse', job_id: 'job-zip', status: 'started' });
    api.getGoogleDriveImportJob.mockResolvedValue(
      importResult({
        conversation_id: 'conv-reuse',
        imported_files: [{ filename: 'repo.zip', size: 4096, chunks_indexed: 12, message: 'Indexed' }],
      })
    );
    const onImported = vi.fn();
    const user = userEvent.setup();

    renderPanel({ onImported });
    await user.click(await screen.findByRole('button', { name: /repo\.zip/i }));
    await user.click(screen.getByRole('button', { name: /import and open chat/i }));
    await waitFor(() => expect(onImported).toHaveBeenCalledTimes(1));

    await user.click(screen.getByRole('button', { name: /repo\.zip/i }));
    await user.click(screen.getByRole('button', { name: /import and open chat/i }));
    await waitFor(() => expect(onImported).toHaveBeenCalledTimes(2));

    expect(api.createConversation).toHaveBeenCalledTimes(1);
    expect(api.importGoogleDriveToConversation).toHaveBeenLastCalledWith(
      'conv-reuse',
      [{ id: 'file-3', name: 'repo.zip', mimeType: 'application/zip', size: '4096' }],
      { background: true }
    );
    expect(api.getGoogleDriveImportJob).toHaveBeenCalledWith('job-zip');
  });

  it('shows live progress while a background import job runs', async () => {
    connectDrive();
    api.createConversation.mockResolvedValue({ id: 'conv-bg', workspace: 'upload' });
    api.importGoogleDriveToConversation.mockResolvedValue({ conversation_id: 'conv-bg', job_id: 'job-bg', status: 'started' });
    let resolveJob;
    api.getGoogleDriveImportJob.mockImplementation(
      () => new Promise((resolve) => {
        resolveJob = resolve;
      })
    );
    const onImported = vi.fn();
    const user = userEvent.setup();

    renderPanel({ onImported });
    await user.click(await screen.findByRole('checkbox', { name: /select project files/i }));
    await user.click(screen.getByRole('button', { name: /import and open chat/i }));

    expect(await screen.findByTestId('drive-import-progress')).toBeInTheDocument();
    expect(screen.getByText(/starting import/i)).toBeInTheDocument();
    expect(api.importGoogleDriveToConversation).toHaveBeenCalledWith(
      'conv-bg',
      [{ id: 'folder-1', name: 'Project Files', mimeType: 'application/vnd.google-apps.folder', size: undefined }],
      { background: true }
    );

    await act(async () => {
      resolveJob(importResult({ conversation_id: 'conv-bg', imported_count: 2 }));
    });

    await waitFor(() => expect(onImported).toHaveBeenCalledTimes(1));
    expect(screen.queryByTestId('drive-import-progress')).not.toBeInTheDocument();
  });

  it('imports into an existing conversation when one is supplied', async () => {
    connectDrive();
    api.importGoogleDriveToConversation.mockResolvedValue(importResult({ conversation_id: 'conv-existing' }));
    const onImported = vi.fn();
    const user = userEvent.setup();

    renderPanel({ conversationId: 'conv-existing', onImported });
    await user.click(await screen.findByRole('button', { name: /policy\.pdf/i }));
    await user.click(screen.getByRole('button', { name: /import and open chat/i }));

    expect(api.createConversation).not.toHaveBeenCalled();
    await waitFor(() => expect(onImported).toHaveBeenCalledWith({ conversationId: 'conv-existing', result: expect.any(Object) }));
  });

  it('reports which files failed while still handing off the imported ones', async () => {
    connectDrive();
    api.createConversation.mockResolvedValue({ id: 'conv-partial', workspace: 'upload' });
    api.importGoogleDriveToConversation.mockResolvedValue(
      importResult({
        conversation_id: 'conv-partial',
        failed_count: 2,
        failed_files: [
          { file_id: 'file-2', file_name: 'service.py', error: 'unsupported encoding' },
          { file_id: 'file-3', file_name: 'repo.zip', error: 'archive exceeded the size limit' },
        ],
      })
    );
    const onImported = vi.fn();
    const user = userEvent.setup();

    renderPanel({ onImported });
    await user.click(await screen.findByRole('button', { name: /policy\.pdf/i }));
    await user.click(screen.getByRole('button', { name: /service\.py/i }));
    await user.click(screen.getByRole('button', { name: /import and open chat/i }));

    expect(await screen.findByText('Imported 1, failed 2')).toBeInTheDocument();
    expect(screen.getByText(/service\.py: unsupported encoding/)).toBeInTheDocument();
    expect(screen.getByText(/repo\.zip: archive exceeded the size limit/)).toBeInTheDocument();
    await waitFor(() => expect(onImported).toHaveBeenCalledTimes(1));
  });

  it('retries only the failed files', async () => {
    connectDrive();
    api.createConversation.mockResolvedValue({ id: 'conv-retry', workspace: 'upload' });
    api.importGoogleDriveToConversation
      .mockResolvedValueOnce(
        importResult({
          conversation_id: 'conv-retry',
          failed_count: 1,
          failed_files: [{ file_id: 'file-2', file_name: 'service.py', error: 'temporary failure' }],
        })
      )
      .mockResolvedValueOnce(importResult({ conversation_id: 'conv-retry', imported_count: 1 }));
    const user = userEvent.setup();

    renderPanel();
    await user.click(await screen.findByRole('button', { name: /policy\.pdf/i }));
    await user.click(screen.getByRole('button', { name: /service\.py/i }));
    await user.click(screen.getByRole('button', { name: /import and open chat/i }));

    const retry = await screen.findByRole('button', { name: /retry failed \(1\)/i });
    await user.click(retry);

    await waitFor(() => expect(api.importGoogleDriveToConversation).toHaveBeenCalledTimes(2));
    expect(api.importGoogleDriveToConversation).toHaveBeenLastCalledWith('conv-retry', [
      { id: 'file-2', name: 'service.py' },
    ]);
  });

  it('reports unchanged files that were skipped', async () => {
    connectDrive();
    api.importGoogleDriveToConversation.mockResolvedValue(
      importResult({
        imported_count: 1,
        skipped_count: 1,
        skipped_files: [{ file_id: 'file-2', file_name: 'service.py', reason: 'unchanged' }],
      })
    );
    const user = userEvent.setup();

    renderPanel();
    await user.click(await screen.findByRole('button', { name: /policy\.pdf/i }));
    await user.click(screen.getByRole('button', { name: /service\.py/i }));
    await user.click(screen.getByRole('button', { name: /import and open chat/i }));

    expect(await screen.findByText(/service\.py skipped: unchanged/)).toBeInTheDocument();
    expect((await screen.findAllByText(/1 unchanged file was skipped/i)).length).toBeGreaterThan(0);
  });

  it('does not hand off when nothing was imported', async () => {
    connectDrive();
    api.createConversation.mockResolvedValue({ id: 'conv-none', workspace: 'upload' });
    api.importGoogleDriveToConversation.mockResolvedValue(
      importResult({
        conversation_id: 'conv-none',
        imported_count: 0,
        failed_count: 1,
        imported_files: [],
        failed_files: [{ file_id: 'file-1', file_name: 'policy.pdf', error: 'No supported content found' }],
      })
    );
    const onImported = vi.fn();
    const user = userEvent.setup();

    renderPanel({ onImported });
    await user.click(await screen.findByRole('button', { name: /policy\.pdf/i }));
    await user.click(screen.getByRole('button', { name: /import and open chat/i }));

    expect(await screen.findByText(/nothing was imported/i)).toBeInTheDocument();
    expect(onImported).not.toHaveBeenCalled();
  });

  it('keeps the import action unavailable without a selection', async () => {
    connectDrive();
    renderPanel();

    expect(await screen.findByRole('button', { name: /import and open chat/i })).toBeDisabled();
    expect(api.importGoogleDriveToConversation).not.toHaveBeenCalled();
  });

  it('surfaces the server error and does not hand off when the import fails', async () => {
    connectDrive();
    api.createConversation.mockResolvedValue({ id: 'conv-boom', workspace: 'upload' });
    api.importGoogleDriveToConversation.mockRejectedValue(new Error('Connect Google Drive before importing files.'));
    const onImported = vi.fn();
    const user = userEvent.setup();

    renderPanel({ onImported });
    await user.click(await screen.findByRole('button', { name: /policy\.pdf/i }));
    await user.click(screen.getByRole('button', { name: /import and open chat/i }));

    expect(await screen.findByText('Connect Google Drive before importing files.')).toBeInTheDocument();
    expect(onImported).not.toHaveBeenCalled();
  });

  it('cancels when the popup is closed without completing authorization', async () => {
    const popup = makePopup();
    window.open.mockReturnValue(popup);
    const user = userEvent.setup();

    renderPanel();
    await user.click(await screen.findByRole('button', { name: /connect google drive/i }));
    await waitFor(() => expect(popup.location.href).toBe('https://accounts.google.com/o/oauth2/v2/auth?state=abc'));

    popup.closed = true;

    await waitFor(
      () => expect(screen.getByText('Google Drive connection was cancelled.')).toBeInTheDocument(),
      { timeout: 3000 }
    );
    expect(screen.getByText('Not connected')).toBeInTheDocument();
  });

  it('disconnects and clears the browser', async () => {
    connectDrive();
    const user = userEvent.setup();

    renderPanel();
    await user.click(await screen.findByRole('button', { name: /disconnect/i }));

    expect(api.disconnectGoogleDrive).toHaveBeenCalledWith('upload');
    await waitFor(() => expect(screen.getByText('Not connected')).toBeInTheDocument());
    expect(screen.queryByText('policy.pdf')).not.toBeInTheDocument();
  });

  it('shows the expired state when the stored token needs re-authorization', async () => {
    api.getGoogleDriveConnection.mockResolvedValue({
      workspace: 'upload',
      connected: false,
      status: 'expired',
      message: 'Google Drive authorization expired. Reconnect to continue.',
    });

    renderPanel();

    expect(await screen.findByText('Connection expired')).toBeInTheDocument();
    expect(screen.getByText('Google Drive authorization expired. Reconnect to continue.')).toBeInTheDocument();
  });
});
