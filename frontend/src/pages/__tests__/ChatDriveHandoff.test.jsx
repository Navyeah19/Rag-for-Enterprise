import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import Chat from '../Chat';
import { AppProvider } from '../../context/AppContext';

const chatFns = vi.hoisted(() => ({
  selectConversation: vi.fn(),
  refreshConversations: vi.fn(),
  createConversation: vi.fn(),
  deleteConversation: vi.fn(),
  renameConversation: vi.fn(),
  sendMessage: vi.fn(),
  regenerateLastResponse: vi.fn(),
  searchConversations: vi.fn(),
  stopGeneration: vi.fn(),
}));

const uploadsFns = vi.hoisted(() => ({
  fetchFiles: vi.fn(),
  uploadFiles: vi.fn(),
  removeFile: vi.fn(),
  reindexFile: vi.fn(),
  clearAll: vi.fn(),
}));

const uploadsState = vi.hoisted(() => ({ files: [], conversationId: null }));
const chatState = vi.hoisted(() => ({ activeConversationId: null, setActive: null }));

vi.mock('../../hooks/useChat', async () => {
  const React = await import('react');
  return {
    useChat: () => {
      const [activeConversationId, setActiveConversationId] = React.useState(null);
      chatState.setActive = setActiveConversationId;
      chatState.activeConversationId = activeConversationId;
      return React.useMemo(
        () => ({
          conversations: [],
          conversationsLoading: false,
          activeConversation: activeConversationId
            ? { id: activeConversationId, title: 'Google Drive import', messages: [], files: [] }
            : null,
          activeConversationId,
          refreshConversations: chatFns.refreshConversations,
          selectConversation: chatFns.selectConversation,
          createConversation: chatFns.createConversation,
          deleteConversation: chatFns.deleteConversation,
          renameConversation: chatFns.renameConversation,
          sendMessage: chatFns.sendMessage,
          regenerateLastResponse: chatFns.regenerateLastResponse,
          searchConversations: chatFns.searchConversations,
          isGenerating: false,
          loadingStage: null,
          stopGeneration: chatFns.stopGeneration,
        }),
        [activeConversationId]
      );
    },
  };
});

vi.mock('../../hooks/useUploads', async (importOriginal) => ({
  ...(await importOriginal()),
  useUploads: () => ({
    files: uploadsState.files,
    storageUsed: 4096,
    uploading: false,
    uploadProgress: 0,
    fetchFiles: uploadsFns.fetchFiles,
    uploadFiles: uploadsFns.uploadFiles,
    removeFile: uploadsFns.removeFile,
    reindexFile: uploadsFns.reindexFile,
    clearAll: uploadsFns.clearAll,
  }),
}));

vi.mock('../../components/Header', () => ({ default: () => <div data-testid="header-stub" /> }));
vi.mock('../../components/Sidebar', () => ({ default: () => <div data-testid="sidebar-stub" /> }));
vi.mock('../../components/ChatWindow', () => ({ default: () => <div data-testid="chat-window-stub" /> }));

const Probe = () => {
  const location = useLocation();
  return <div data-testid="probe">{JSON.stringify({ pathname: location.pathname, state: location.state })}</div>;
};

const openChat = async (entry) => {
  const view = render(
    <MemoryRouter initialEntries={[entry]}>
      <AppProvider>
        <Routes>
          <Route
            path="/chat/:mode"
            element={
              <>
                <Chat />
                <Probe />
              </>
            }
          />
        </Routes>
      </AppProvider>
    </MemoryRouter>
  );
  const docsTab = await screen.findByRole('tab', { name: /documents & chunks/i });
  fireEvent.click(docsTab);
  await screen.findByText('Upload documents');
  return view;
};

describe('Upload File chat Google Drive handoff', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    uploadsState.files = [];
    chatState.activeConversationId = null;
    chatState.setActive = null;
    uploadsFns.fetchFiles.mockImplementation(async (conversationId) => {
      chatState.activeConversationId = conversationId;
    });
    chatFns.selectConversation.mockImplementation(async (conversationId) => {
      chatState.setActive?.(conversationId);
    });
  });

  it('selects the imported conversation and clears the handoff state', async () => {
    await openChat({ pathname: '/chat/upload', state: { driveImportConversationId: 'conv-drive' } });

    await waitFor(() => expect(chatFns.selectConversation).toHaveBeenCalledWith('conv-drive'));
    await waitFor(() => expect(uploadsFns.fetchFiles).toHaveBeenCalledWith('conv-drive'));
    expect(screen.getByTestId('probe')).toHaveTextContent(
      JSON.stringify({ pathname: '/chat/upload', state: {} })
    );
  });

  it('shows the imported files in the document list, without any Drive connector UI', async () => {
    const view = await openChat({ pathname: '/chat/upload', state: { driveImportConversationId: 'conv-drive' } });
    await waitFor(() => expect(uploadsFns.fetchFiles).toHaveBeenCalledWith('conv-drive'));

    uploadsState.files = [{ id: 'f-1', filename: 'policy.pdf', size: 2048, status: 'indexed' }];
    view.rerender(
      <MemoryRouter initialEntries={[{ pathname: '/chat/upload', state: {} }]}>
        <AppProvider>
          <Routes>
            <Route
              path="/chat/:mode"
              element={
                <>
                  <Chat />
                  <Probe />
                </>
              }
            />
          </Routes>
        </AppProvider>
      </MemoryRouter>
    );

    expect(await screen.findByText('policy.pdf')).toBeInTheDocument();
    expect(screen.getByText('Uploaded Files (1)')).toBeInTheDocument();
    expect(screen.queryByText(/google drive/i)).not.toBeInTheDocument();
  });

  it('leaves the conversation untouched when no import was handed over', async () => {
    await openChat('/chat/upload');

    expect(chatFns.selectConversation).not.toHaveBeenCalled();
    expect(uploadsFns.fetchFiles).toHaveBeenCalledWith(null);
  });

  it('ignores a handoff state on the enterprise workspace', async () => {
    render(
      <MemoryRouter initialEntries={[{ pathname: '/chat/enterprise', state: { driveImportConversationId: 'conv-drive' } }]}>
        <AppProvider>
          <Routes>
            <Route path="/chat/:mode" element={<Chat />} />
          </Routes>
        </AppProvider>
      </MemoryRouter>
    );

    await waitFor(() => expect(chatFns.refreshConversations).toHaveBeenCalled());
    expect(chatFns.selectConversation).not.toHaveBeenCalled();
  });
});
