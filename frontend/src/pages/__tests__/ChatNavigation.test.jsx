import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom';
import Chat from '../Chat';
import { AppProvider } from '../../context/AppContext';

const conversations = [
  { id: 'conv-1', title: 'What is our company leave policy?' },
  { id: 'conv-2', title: 'Connector A D56F incident review' },
];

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

vi.mock('../../hooks/useChat', () => ({
  useChat: () => ({
    conversations,
    conversationsLoading: false,
    activeConversation: null,
    activeConversationId: null,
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
}));

vi.mock('../../hooks/useUploads', async (importOriginal) => ({
  ...(await importOriginal()),
  useUploads: () => ({
    files: [],
    storageUsed: 0,
    uploading: false,
    uploadProgress: 0,
    fetchFiles: vi.fn(),
    uploadFiles: vi.fn(),
    removeFile: vi.fn(),
    reindexFile: vi.fn(),
    clearAll: vi.fn(),
  }),
}));

vi.mock('../../services/api', async (importOriginal) => ({
  ...(await importOriginal()),
  kbListDocuments: vi.fn().mockResolvedValue([
    {
      filename: 'handbook.pdf',
      size: 4096,
      status: 'indexed',
      chunk_count: 2,
      category: 'Documents',
      source_type: 'pdf',
    },
  ]),
  kbGetStats: vi.fn().mockResolvedValue({
    total_documents: 1,
    total_chunks: 2,
    indexed_documents: 1,
    pending_documents: 0,
    failed_documents: 0,
    skipped_documents: 0,
  }),
  kbGetSyncStatus: vi.fn().mockResolvedValue(null),
  kbGetHealth: vi.fn().mockResolvedValue(null),
  kbGetVersions: vi.fn().mockResolvedValue([]),
  kbGetIndexJob: vi.fn().mockResolvedValue({ status: 'idle' }),
  kbGetDocumentChunks: vi.fn().mockResolvedValue({
    filename: 'handbook.pdf',
    total_chunks: 2,
    returned_chunks: 2,
    truncated: false,
    chunks: [
      { id: 'c-1', index: 1, page: 3, text: 'Employees receive 20 paid leave days.' },
    ],
  }),
  getRecentMemory: vi.fn().mockResolvedValue([]),
  listWorkspaces: vi.fn().mockResolvedValue([]),
}));

vi.mock('../../components/Header', () => ({ default: () => <div data-testid="header-stub" /> }));
vi.mock('../../components/ChatWindow', () => ({ default: () => <div data-testid="chat-window-stub" /> }));

const LocationProbe = () => {
  const location = useLocation();
  return <div data-testid="pathname">{location.pathname}</div>;
};

const renderChat = (entry = '/chat/enterprise') =>
  render(
    <MemoryRouter initialEntries={[entry]}>
      <AppProvider>
        <Routes>
          <Route
            path="/chat/:mode"
            element={
              <>
                <Chat />
                <LocationProbe />
              </>
            }
          />
          <Route
            path="/change-impact"
            element={
              <>
                <div>Change Impact Analyzer page</div>
                <LocationProbe />
              </>
            }
          />
        </Routes>
      </AppProvider>
    </MemoryRouter>
  );

describe('Chat navigation', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('shows the conversation history on first render without expanding the sidebar', () => {
    renderChat();

    expect(screen.getByText('Conversation history')).toBeInTheDocument();
    expect(screen.getByText('What is our company leave policy?')).toBeInTheDocument();
    expect(screen.getByText('Connector A D56F incident review')).toBeInTheDocument();
  });

  it('renders full conversation titles with ellipsis only when needed and tooltips', () => {
    renderChat();

    const title = screen.getByText('What is our company leave policy?');
    expect(title).toHaveAttribute('title', 'What is our company leave policy?');
    expect(title.className).toContain('truncate');
    expect(title.className).not.toContain('line-clamp-2');
    // The history list itself scrolls so long histories stay usable.
    expect(title.closest('[class*="overflow-y-auto"]')).not.toBeNull();
  });

  it('keeps existing conversation selection working', () => {
    renderChat();

    fireEvent.click(screen.getByText('Connector A D56F incident review'));

    expect(chatFns.selectConversation).toHaveBeenCalledWith('conv-2');
  });

  it('opens the existing Change Impact Analyzer page from the sidebar', async () => {
    renderChat();

    fireEvent.click(screen.getByRole('button', { name: 'Change Impact Analyzer' }));

    expect(await screen.findByText('Change Impact Analyzer page')).toBeInTheDocument();
    expect(screen.getByTestId('pathname')).toHaveTextContent('/change-impact');
  });

  it('collapses and re-expands the sidebar without losing conversation history', async () => {
    renderChat();

    fireEvent.click(screen.getByRole('button', { name: 'Collapse sidebar' }));
    await waitFor(() =>
      expect(screen.queryByText('What is our company leave policy?')).not.toBeInTheDocument()
    );

    fireEvent.click(screen.getByRole('button', { name: 'Expand sidebar' }));
    expect(await screen.findByText('What is our company leave policy?')).toBeInTheDocument();
  });

  it('still loads conversations for the selected workspace', () => {
    renderChat();

    expect(chatFns.refreshConversations).toHaveBeenCalled();
  });

  it('switches cleanly between Chat, Documents & Chunks, and Memory without a right-side panel', async () => {
    renderChat();

    expect(screen.getByTestId('chat-window-stub')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Expand right panel' })).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('tab', { name: /documents & chunks/i }));
    expect(await screen.findByText('handbook.pdf')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /details & chunks/i }));
    expect(await screen.findByText('Employees receive 20 paid leave days.')).toBeInTheDocument();
    expect(screen.getByText('Page 3')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('tab', { name: /memory/i }));
    expect(await screen.findByRole('heading', { name: 'Long-term Memory' })).toBeInTheDocument();

    // Selecting a conversation returns straight to Chat.
    fireEvent.click(screen.getByText('What is our company leave policy?'));
    expect(await screen.findByTestId('chat-window-stub')).toBeInTheDocument();
    expect(chatFns.selectConversation).toHaveBeenCalledWith('conv-1');
  });
});
