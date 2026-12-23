import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import Admin from '../Admin';

const api = vi.hoisted(() => ({
  adminStats: vi.fn(),
  createConnector: vi.fn(),
  createConversation: vi.fn(),
  deleteConnector: vi.fn(),
  getGoogleDriveAccount: vi.fn(),
  getGoogleDriveConnection: vi.fn(),
  getGoogleDriveImportJob: vi.fn(),
  importGoogleDriveToConversation: vi.fn(),
  listConnectors: vi.fn(),
  listGoogleDriveFiles: vi.fn(),
  listWorkspaces: vi.fn(),
  runConnector: vi.fn(),
}));

vi.mock('../../services/api', async (importOriginal) => ({
  ...(await importOriginal()),
  ...api,
}));

vi.mock('../../context/AuthContext', () => ({
  useAuth: () => ({ user: { id: 'u-1', email: 'admin@corp.test', name: 'Admin', role: 'admin' } }),
}));

const Probe = () => {
  const location = useLocation();
  return <div data-testid="probe">{JSON.stringify({ pathname: location.pathname, state: location.state })}</div>;
};

const renderAdmin = async () => {
  render(
    <MemoryRouter initialEntries={['/admin']}>
      <Routes>
        <Route path="/admin" element={<Admin />} />
        <Route path="/chat/:mode" element={<Probe />} />
      </Routes>
    </MemoryRouter>
  );
  await userEvent.click(await screen.findByRole('button', { name: /^connectors$/i }));
};

const drivePdf = { id: 'file-1', name: 'policy.pdf', mimeType: 'application/pdf', size: '2048' };

describe('Admin connectors tab', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.adminStats.mockResolvedValue({
      total_users: 3,
      total_conversations: 8,
      total_documents: 12,
      total_chunks: 340,
      active_sessions: 2,
    });
    api.listConnectors.mockResolvedValue([
      {
        id: 'conn-local',
        name: 'Ops folder',
        type: 'local_folder',
        workspace: 'enterprise',
        status: 'success',
        file_count: 5,
        chunk_count: 50,
        processed_chunks: 0,
        total_chunks: 0,
        last_run_at: null,
        error: null,
      },
    ]);
    api.listWorkspaces.mockResolvedValue([{ name: 'enterprise' }, { name: 'upload' }]);
    api.getGoogleDriveAccount.mockResolvedValue({ name: 'Admin', email: 'admin@corp.test' });
    api.getGoogleDriveConnection.mockResolvedValue({ workspace: 'upload', connected: false, status: 'not_connected' });
  });

  it('renders the Google Drive card and the existing connector list', async () => {
    await renderAdmin();

    expect(await screen.findByRole('heading', { name: 'Google Drive' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /connect google drive/i })).toBeInTheDocument();
    expect(screen.getByText('Ops folder')).toBeInTheDocument();
    expect(screen.getAllByRole('button', { name: /^run$/i })).toHaveLength(1);
    expect(screen.getByTitle('Delete connector')).toBeInTheDocument();
  });

  it('drops the connector creation fields', async () => {
    await renderAdmin();

    await screen.findByRole('heading', { name: 'Google Drive' });
    expect(screen.queryByText('Create connector')).not.toBeInTheDocument();
    expect(screen.queryByPlaceholderText('Connector name')).not.toBeInTheDocument();
    expect(screen.queryByPlaceholderText(/config json/i)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /^create$/i })).not.toBeInTheDocument();
    expect(api.createConnector).not.toHaveBeenCalled();
  });

  it('hides the connectors stat card on the overview tab', async () => {
    render(
      <MemoryRouter initialEntries={['/admin']}>
        <Routes>
          <Route path="/admin" element={<Admin />} />
        </Routes>
      </MemoryRouter>
    );

    await waitFor(() => expect(api.adminStats).toHaveBeenCalled());
    expect(screen.getByText('Users', { selector: 'p' })).toBeInTheDocument();
    expect(screen.queryByText('Connectors', { selector: 'p' })).not.toBeInTheDocument();
  });

  it('runs and deletes existing connectors as before', async () => {
    api.runConnector.mockResolvedValue({ status: 'success', files_indexed: 5, chunks_indexed: 50 });
    api.deleteConnector.mockResolvedValue({ deleted: true });
    vi.stubGlobal('confirm', vi.fn(() => true));
    await renderAdmin();

    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /^run$/i }));
    await waitFor(() => expect(api.runConnector).toHaveBeenCalledWith('conn-local'));

    await user.click(screen.getByTitle('Delete connector'));
    await waitFor(() => expect(api.deleteConnector).toHaveBeenCalledWith('conn-local'));
    vi.unstubAllGlobals();
  });

  it('hands an imported Google Drive conversation over to the Upload File chat', async () => {
    api.getGoogleDriveConnection.mockResolvedValue({ workspace: 'upload', connected: true, status: 'connected' });
    api.listGoogleDriveFiles.mockResolvedValue({ files: [drivePdf], next_page_token: null });
    api.createConversation.mockResolvedValue({ id: 'conv-import', workspace: 'upload', title: 'Google Drive import' });
    api.importGoogleDriveToConversation.mockResolvedValue({
      conversation_id: 'conv-import',
      imported_count: 1,
      failed_count: 0,
      imported_files: [{ filename: 'policy.pdf', size: 2048, chunks_indexed: 6, message: 'Indexed' }],
      failed_files: [],
    });

    await renderAdmin();

    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /policy\.pdf/i }));
    await user.click(screen.getByRole('button', { name: /import and open chat/i }));

    await waitFor(() => expect(screen.getByTestId('probe')).toBeInTheDocument());
    expect(screen.getByTestId('probe')).toHaveTextContent(
      JSON.stringify({ pathname: '/chat/upload', state: { driveImportConversationId: 'conv-import' } })
    );
    expect(api.createConversation).toHaveBeenCalledWith('upload', 'Google Drive import');
  });

  it('stays on the connectors page when a Drive import produces nothing', async () => {
    api.getGoogleDriveConnection.mockResolvedValue({ workspace: 'upload', connected: true, status: 'connected' });
    api.listGoogleDriveFiles.mockResolvedValue({ files: [drivePdf], next_page_token: null });
    api.createConversation.mockResolvedValue({ id: 'conv-empty', workspace: 'upload' });
    api.importGoogleDriveToConversation.mockResolvedValue({
      conversation_id: 'conv-empty',
      imported_count: 0,
      failed_count: 1,
      imported_files: [],
      failed_files: [{ file_id: 'file-1', file_name: 'policy.pdf', error: 'Unsupported document' }],
    });

    await renderAdmin();

    const user = userEvent.setup();
    await user.click(await screen.findByRole('button', { name: /policy\.pdf/i }));
    await user.click(screen.getByRole('button', { name: /import and open chat/i }));

    await waitFor(() => expect(screen.getByText('Imported 0, failed 1')).toBeInTheDocument());
    expect(screen.queryByTestId('probe')).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Admin' })).toBeInTheDocument();
  });
});
