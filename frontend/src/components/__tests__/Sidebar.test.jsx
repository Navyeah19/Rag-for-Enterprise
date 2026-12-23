import { describe, it, expect, vi, beforeEach } from 'vitest';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import Sidebar from '../Sidebar';
import { listWorkspaces } from '../../services/api';

vi.mock('../../services/api', () => ({
  listWorkspaces: vi.fn().mockResolvedValue([
    { name: 'enterprise', display_name: 'Enterprise' },
    { name: 'upload', display_name: 'Upload Workspace' },
  ]),
}));

const daysAgo = (days) => {
  const now = new Date();
  return new Date(now.getFullYear(), now.getMonth(), now.getDate() - days, 12).toISOString();
};

const conversations = [
  { id: 'conv-1', title: 'What is our company leave policy?', updated_at: daysAgo(0) },
  { id: 'conv-2', title: 'Connector A D56F incident review', updated_at: daysAgo(1) },
];

const baseProps = {
  workspace: 'enterprise',
  conversations,
  conversationsLoading: false,
  activeConversationId: null,
  onNewChat: vi.fn(),
  onSelectConversation: vi.fn(),
  onDeleteConversation: vi.fn(),
  onRenameConversation: vi.fn(),
  onSearch: vi.fn(),
  storageUsed: 0,
  onSwitchWorkspace: vi.fn(),
  onBack: vi.fn(),
  onOpenChangeImpact: vi.fn(),
  collapsed: false,
  onToggleCollapse: vi.fn(),
};

const renderSidebar = (overrides = {}) =>
  render(<Sidebar {...baseProps} {...overrides} />);

const openMenu = (title) =>
  fireEvent.click(screen.getByRole('button', { name: `Conversation options for ${title}` }));

describe('Sidebar conversation history', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('lays conversations out in a single full-width column with readable titles', () => {
    renderSidebar();

    expect(screen.getByText('Conversation history')).toBeInTheDocument();
    const list = screen.getByTestId('conversation-list');
    expect(list).toHaveClass('flex', 'flex-col');
    expect(list.className).not.toMatch(/grid/);

    const rows = within(list).getAllByRole('listitem');
    expect(rows).toHaveLength(2);
    rows.forEach((row) => expect(row).toHaveClass('w-full'));

    const title = screen.getByText('What is our company leave policy?');
    expect(title).toHaveAttribute('title', 'What is our company leave policy?');
    expect(title).toHaveClass('truncate');
  });

  it('groups conversations into reliable date buckets', () => {
    renderSidebar({
      conversations: [
        { id: 'today', title: 'What is our company leave policy?', updated_at: daysAgo(0) },
        { id: 'yesterday', title: 'Explain the employee handbook', updated_at: daysAgo(1) },
        { id: 'week', title: 'Compare annual and sick leave', updated_at: daysAgo(3) },
        { id: 'older', title: 'Summarize project milestones', updated_at: daysAgo(30) },
      ],
    });

    expect(screen.getByRole('region', { name: 'Today' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Yesterday' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Previous 7 days' })).toBeInTheDocument();
    expect(screen.getByRole('region', { name: 'Older' })).toBeInTheDocument();

    expect(
      within(screen.getByRole('region', { name: 'Today' })).getByText('What is our company leave policy?')
    ).toBeInTheDocument();
    expect(
      within(screen.getByRole('region', { name: 'Older' })).getByText('Summarize project milestones')
    ).toBeInTheDocument();
  });

  it('does not invent a date for conversations without a timestamp', () => {
    renderSidebar({ conversations: [{ id: 'no-date', title: 'Untitled work' }] });

    expect(screen.getByRole('region', { name: 'Undated' })).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Today' })).not.toBeInTheDocument();
  });

  it('selects an existing conversation when its title is clicked', () => {
    renderSidebar();

    fireEvent.click(screen.getByText('What is our company leave policy?'));

    expect(baseProps.onSelectConversation).toHaveBeenCalledWith('conv-1');
  });

  it('opens a three-dot menu with Rename and Delete for each conversation', () => {
    renderSidebar();

    openMenu('Connector A D56F incident review');

    const menu = screen.getByRole('menu', { name: 'Options for Connector A D56F incident review' });
    expect(within(menu).getByRole('menuitem', { name: 'Rename' })).toBeInTheDocument();
    expect(within(menu).getByRole('menuitem', { name: 'Delete' })).toBeInTheDocument();
    expect(baseProps.onDeleteConversation).not.toHaveBeenCalled();
  });

  it('renames through the menu and sends the new title', async () => {
    renderSidebar();
    openMenu('What is our company leave policy?');
    fireEvent.click(screen.getByRole('menuitem', { name: 'Rename' }));

    const input = screen.getByRole('textbox', { name: 'Rename What is our company leave policy?' });
    fireEvent.change(input, { target: { value: 'Leave policy overview' } });
    fireEvent.keyDown(input, { key: 'Enter' });

    await waitFor(() =>
      expect(baseProps.onRenameConversation).toHaveBeenCalledWith('conv-1', 'Leave policy overview')
    );
  });

  it('cancels an inline rename with Escape without saving', async () => {
    renderSidebar();
    openMenu('What is our company leave policy?');
    fireEvent.click(screen.getByRole('menuitem', { name: 'Rename' }));

    const input = screen.getByRole('textbox', { name: 'Rename What is our company leave policy?' });
    fireEvent.change(input, { target: { value: 'Discarded title' } });
    fireEvent.keyDown(input, { key: 'Escape' });

    await waitFor(() =>
      expect(screen.queryByRole('textbox', { name: /^Rename / })).not.toBeInTheDocument()
    );
    expect(baseProps.onRenameConversation).not.toHaveBeenCalled();
  });

  it('cancels an inline rename with the cancel button without saving', async () => {
    renderSidebar();
    openMenu('What is our company leave policy?');
    fireEvent.click(screen.getByRole('menuitem', { name: 'Rename' }));

    const input = screen.getByRole('textbox', { name: 'Rename What is our company leave policy?' });
    fireEvent.change(input, { target: { value: 'Discarded title' } });
    const cancel = screen.getByRole('button', { name: 'Cancel rename' });
    fireEvent.mouseDown(cancel);
    fireEvent.click(cancel);

    await waitFor(() =>
      expect(screen.queryByRole('textbox', { name: /^Rename / })).not.toBeInTheDocument()
    );
    expect(baseProps.onRenameConversation).not.toHaveBeenCalled();
  });

  it('asks for confirmation before deleting and only deletes the selected conversation', async () => {
    renderSidebar();
    openMenu('What is our company leave policy?');
    fireEvent.click(screen.getByRole('menuitem', { name: 'Delete' }));

    const dialog = screen.getByRole('dialog', { name: 'Delete conversation?' });
    expect(dialog).toBeInTheDocument();
    expect(within(dialog).getByText(/What is our company leave policy\?/)).toBeInTheDocument();
    expect(baseProps.onDeleteConversation).not.toHaveBeenCalled();

    fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }));
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument();
    expect(baseProps.onDeleteConversation).not.toHaveBeenCalled();
  });

  it('deletes the selected conversation after confirmation', async () => {
    const onDeleteConversation = vi.fn().mockResolvedValue(undefined);
    renderSidebar({ onDeleteConversation });
    openMenu('Connector A D56F incident review');
    fireEvent.click(screen.getByRole('menuitem', { name: 'Delete' }));

    const dialog = screen.getByRole('dialog', { name: 'Delete conversation?' });
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }));

    await waitFor(() => expect(onDeleteConversation).toHaveBeenCalledWith('conv-2'));
    expect(onDeleteConversation).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument());
  });

  it('shows the backend title after a rename is persisted and the list reloads', () => {
    const { rerender } = renderSidebar();
    rerender(
      <Sidebar
        {...baseProps}
        conversations={[
          { ...conversations[0], title: 'Leave policy overview' },
          conversations[1],
        ]}
      />
    );

    expect(screen.getByText('Leave policy overview')).toBeInTheDocument();
    expect(screen.queryByText('What is our company leave policy?')).not.toBeInTheDocument();
  });

  it('searches conversations and shows the matching results', async () => {
    const onSearch = vi.fn().mockResolvedValue([
      { id: 'conv-1', title: 'What is our company leave policy?', updated_at: daysAgo(0) },
    ]);
    renderSidebar({ onSearch });

    fireEvent.change(screen.getByRole('textbox', { name: 'Search conversations' }), {
      target: { value: 'leave' },
    });

    await waitFor(() => expect(onSearch).toHaveBeenCalledWith('leave'));
    expect(await screen.findByText('Search results')).toBeInTheDocument();
    expect(screen.getByText('What is our company leave policy?')).toBeInTheDocument();
    expect(screen.queryByText('Connector A D56F incident review')).not.toBeInTheDocument();
  });

  it('exposes the New Chat and workspace controls', async () => {
    renderSidebar();

    fireEvent.click(screen.getByRole('button', { name: 'New Chat' }));
    expect(baseProps.onNewChat).toHaveBeenCalledTimes(1);

    expect(screen.getByText('Workspace')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Switch workspace' }));
    fireEvent.click(await screen.findByRole('option', { name: /Upload Workspace/ }));
    expect(baseProps.onSwitchWorkspace).toHaveBeenCalledWith('upload');
  });

  it('keeps a long workspace list inside the dropdown so conversation history stays primary', async () => {
    listWorkspaces.mockResolvedValueOnce(
      Array.from({ length: 40 }, (_, index) => ({
        name: index === 0 ? 'enterprise' : `conn-a-${index}`,
        display_name: index === 0 ? 'Enterprise' : `Connector A ${index}`,
      }))
    );
    renderSidebar();

    expect(screen.getByText('Conversation history')).toBeInTheDocument();
    expect(screen.getByText('What is our company leave policy?')).toBeInTheDocument();
    expect(screen.queryByRole('listbox', { name: 'Workspaces' })).not.toBeInTheDocument();
    expect(screen.queryByText('Connector A 7')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Switch workspace' }));

    const listbox = screen.getByRole('listbox', { name: 'Workspaces' });
    expect(await within(listbox).findByText('Connector A 7')).toBeInTheDocument();
    expect(within(listbox).getAllByRole('option')).toHaveLength(40);
    expect(screen.getByText('What is our company leave policy?')).toBeInTheDocument();
  });

  it('exposes a labelled Change Impact Analyzer entry that opens the existing route', () => {
    renderSidebar();

    fireEvent.click(screen.getByRole('button', { name: 'Change Impact Analyzer' }));

    expect(baseProps.onOpenChangeImpact).toHaveBeenCalledTimes(1);
  });

  it('collapses to a rail without conversation titles and still exposes the analyzer', () => {
    renderSidebar({ collapsed: true });

    const rail = screen.getByTestId('sidebar-thin-rail');
    expect(rail).toBeInTheDocument();
    expect(rail.closest('aside')).toHaveStyle({ width: '68px', minWidth: '68px', maxWidth: '68px' });
    expect(rail.closest('aside')).toHaveClass('is-collapsed');
    expect(screen.queryByText('What is our company leave policy?')).not.toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Expand sidebar' })).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Change Impact Analyzer' }));

    expect(baseProps.onOpenChangeImpact).toHaveBeenCalledTimes(1);
  });

  it('toggles between collapsed and expanded states from the chevron', () => {
    const { rerender } = renderSidebar();

    fireEvent.click(screen.getByRole('button', { name: 'Collapse sidebar' }));
    expect(baseProps.onToggleCollapse).toHaveBeenCalledTimes(1);

    rerender(<Sidebar {...baseProps} collapsed />);
    expect(screen.getByRole('button', { name: 'Expand sidebar' })).toBeInTheDocument();
  });
});
