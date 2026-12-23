import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, act } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import Admin from '../Admin';

const api = vi.hoisted(() => ({
  adminStats: vi.fn(),
  listUsers: vi.fn(),
  listWorkspaces: vi.fn(),
  listConnectors: vi.fn(),
  getGoogleDriveAccount: vi.fn(),
  getGoogleDriveConnection: vi.fn(),
}));

vi.mock('../../services/api', async (importOriginal) => ({
  ...(await importOriginal()),
  ...api,
}));

vi.mock('../../context/AuthContext', () => ({
  useAuth: () => ({ user: { id: 'u-1', email: 'admin@corp.test', name: 'Admin', role: 'admin' } }),
}));

const renderAdmin = () =>
  render(
    <MemoryRouter initialEntries={['/admin']}>
      <Admin />
    </MemoryRouter>
  );

describe('Admin tabs hover behavior', () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.clearAllMocks();
    api.adminStats.mockResolvedValue({ users: 1, workspaces: 1 });
    api.listUsers.mockResolvedValue([]);
    api.listWorkspaces.mockResolvedValue([]);
    api.listConnectors.mockResolvedValue([]);
    api.getGoogleDriveAccount.mockResolvedValue({});
    api.getGoogleDriveConnection.mockResolvedValue({ connected: false });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it('debounces rapid continuous hover and only switches to the tab where the cursor settles', () => {
    renderAdmin();

    const overviewBtn = screen.getByRole('button', { name: 'Overview' });
    const usersBtn = screen.getByRole('button', { name: 'Users' });
    const workspacesBtn = screen.getByRole('button', { name: 'Workspaces' });
    const connectorsBtn = screen.getByRole('button', { name: 'Connectors' });

    expect(overviewBtn).toHaveAttribute('aria-current', 'page');

    fireEvent.mouseEnter(usersBtn);
    act(() => { vi.advanceTimersByTime(50); });
    fireEvent.mouseEnter(workspacesBtn);
    act(() => { vi.advanceTimersByTime(50); });
    fireEvent.mouseEnter(connectorsBtn);
    act(() => { vi.advanceTimersByTime(50); });

    // None of the swept-over tabs should have mounted yet
    expect(overviewBtn).toHaveAttribute('aria-current', 'page');
    expect(api.listUsers).not.toHaveBeenCalled();
    expect(api.listWorkspaces).not.toHaveBeenCalled();
    expect(api.listConnectors).not.toHaveBeenCalled();

    // Settling on Connectors switches cleanly once
    act(() => { vi.advanceTimersByTime(100); });
    expect(connectorsBtn).toHaveAttribute('aria-current', 'page');
    expect(api.listConnectors).toHaveBeenCalledTimes(1);
    expect(api.listUsers).not.toHaveBeenCalled();
    expect(api.listWorkspaces).not.toHaveBeenCalled();
  });

  it('cancels pending hover switch when leaving the rail or returning to the active tab', () => {
    renderAdmin();

    const nav = screen.getByRole('navigation', { name: 'Admin sections' });
    const overviewBtn = screen.getByRole('button', { name: 'Overview' });
    const usersBtn = screen.getByRole('button', { name: 'Users' });

    fireEvent.mouseEnter(usersBtn);
    expect(usersBtn).toHaveClass('is-active');
    fireEvent.mouseLeave(nav);
    expect(overviewBtn).toHaveClass('is-active');
    act(() => { vi.advanceTimersByTime(250); });
    expect(overviewBtn).toHaveAttribute('aria-current', 'page');
    expect(api.listUsers).not.toHaveBeenCalled();

    fireEvent.mouseEnter(usersBtn);
    fireEvent.mouseEnter(overviewBtn);
    act(() => { vi.advanceTimersByTime(250); });
    expect(overviewBtn).toHaveAttribute('aria-current', 'page');
    expect(api.listUsers).not.toHaveBeenCalled();
  });

  it('switches immediately on click and clears any pending hover timer', () => {
    renderAdmin();

    const usersBtn = screen.getByRole('button', { name: 'Users' });
    const workspacesBtn = screen.getByRole('button', { name: 'Workspaces' });

    fireEvent.mouseEnter(usersBtn);
    fireEvent.click(workspacesBtn);

    expect(workspacesBtn).toHaveAttribute('aria-current', 'page');
    expect(usersBtn).not.toHaveAttribute('aria-current');
    act(() => { vi.advanceTimersByTime(250); });
    // Pending hover to Users must not override the click to Workspaces
    expect(workspacesBtn).toHaveAttribute('aria-current', 'page');
    expect(usersBtn).not.toHaveAttribute('aria-current');
    expect(api.listWorkspaces).toHaveBeenCalledTimes(1);
  });
});
