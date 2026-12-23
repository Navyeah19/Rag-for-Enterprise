import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { AppRoutes } from '../App';
import { AuthProvider } from '../context/AuthContext';
import { AppProvider } from '../context/AppContext';

const api = vi.hoisted(() => ({
  getMe: vi.fn(),
  login: vi.fn(),
  logout: vi.fn(),
  listWorkspaces: vi.fn(),
}));

vi.mock('../services/api', () => ({
  API_URL: 'http://127.0.0.1:8000',
  getMe: api.getMe,
  login: api.login,
  logout: api.logout,
  listWorkspaces: api.listWorkspaces,
  setAccessToken: vi.fn(),
  clearAccessToken: vi.fn(),
}));

vi.mock('../pages/Chat', async () => {
  const { useParams } = await import('react-router-dom');
  return { default: () => <div data-testid="chat-screen">chat:{useParams().mode}</div> };
});
vi.mock('../pages/ChangeImpact', () => ({ default: () => <div data-testid="cia-screen">cia</div> }));
vi.mock('../pages/Admin', () => ({ default: () => <div data-testid="admin-screen">admin</div> }));

const USER = {
  id: 'u-1',
  email: 'admin@querya.local',
  name: 'System Administrator',
  role: 'admin',
  workspaces: [{ workspace: 'enterprise', role: 'admin' }],
};

const LocationProbe = () => {
  const location = useLocation();
  return <div data-testid="pathname">{location.pathname}</div>;
};

const renderApp = (entry = '/') =>
  render(
    <MemoryRouter initialEntries={[entry]}>
      <AuthProvider>
        <AppProvider>
          <AppRoutes />
          <LocationProbe />
        </AppProvider>
      </AuthProvider>
    </MemoryRouter>
  );

const workspaceSelection = () =>
  screen.findByText(/your company's knowledge/i);

const signInForm = async () => {
  await screen.findByRole('heading', { name: 'Sign in' });
  return {
    email: screen.getByLabelText(/email/i),
    password: screen.getByLabelText(/password/i),
    submit: screen.getByRole('button', { name: /sign in/i }),
  };
};

describe('Authentication routing', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
    api.getMe.mockRejectedValue(new Error('no session'));
    api.login.mockResolvedValue({ user: USER });
    api.logout.mockResolvedValue(undefined);
    api.listWorkspaces.mockResolvedValue([]);
  });

  it('shows the login page first for an unauthenticated visitor', async () => {
    renderApp('/');

    await signInForm();
    await waitFor(() => expect(screen.getByTestId('pathname')).toHaveTextContent('/login'));
  });

  it('blocks unauthenticated access to chat and CIA', async () => {
    const chat = renderApp('/chat/enterprise');
    await signInForm();
    expect(screen.queryByTestId('chat-screen')).not.toBeInTheDocument();
    chat.unmount();

    renderApp('/change-impact');
    await signInForm();
    expect(screen.queryByTestId('cia-screen')).not.toBeInTheDocument();
  });

  it('navigates to About after a successful login', async () => {
    const user = userEvent.setup();
    renderApp('/login');
    const form = await signInForm();

    await user.type(form.email, 'admin@querya.local');
    await user.type(form.password, 'secret-password');
    await user.click(form.submit);

    expect(await screen.findByRole('heading', { name: 'About Querya' })).toBeInTheDocument();
    expect(screen.getByTestId('pathname')).toHaveTextContent('/about');
    expect(api.login).toHaveBeenCalledWith('admin@querya.local', 'secret-password');
    expect(localStorage.getItem('querya.access_token')).toBeNull();
    expect(localStorage.getItem('querya.refresh_token')).toBeNull();
  });

  it('opens the enterprise chat from workspace selection', async () => {
    const user = userEvent.setup();
    api.getMe.mockResolvedValue(USER);
    renderApp('/workspaces');

    await workspaceSelection();
    await user.click(screen.getByTestId('open-workspace-enterprise'));

    expect(await screen.findByTestId('chat-screen')).toHaveTextContent('chat:enterprise');
    expect(screen.getByTestId('pathname')).toHaveTextContent('/chat/enterprise');
  });

  it('opens the document workspace chat from workspace selection in one click', async () => {
    const user = userEvent.setup();
    api.getMe.mockResolvedValue(USER);
    renderApp('/workspaces');

    await workspaceSelection();
    await user.click(screen.getByTestId('open-workspace-upload'));

    expect(await screen.findByTestId('chat-screen')).toHaveTextContent('chat:upload');
    expect(screen.getByTestId('pathname')).toHaveTextContent('/chat/upload');
  });

  it('restores an existing session from /auth/me', async () => {
    api.getMe.mockResolvedValue(USER);
    renderApp('/');

    await screen.findByRole('heading', { name: 'About Querya' });
    expect(screen.getByTestId('pathname')).toHaveTextContent('/about');
    expect(api.getMe).toHaveBeenCalledTimes(1);
  });

  it('returns an invalid or expired session to login without retrying', async () => {
    renderApp('/workspaces');

    await signInForm();
    expect(screen.getByTestId('pathname')).toHaveTextContent('/login');
    expect(api.getMe).toHaveBeenCalledTimes(1);
  });

  it('keeps the Change Impact Analyzer reachable only when authenticated', async () => {
    api.getMe.mockResolvedValue(USER);
    const view = renderApp('/workspaces');
    await workspaceSelection();

    await userEvent.setup().click(
      screen.getByRole('button', { name: 'Change Impact Analyzer' })
    );
    expect(await screen.findByTestId('cia-screen')).toBeInTheDocument();
    expect(screen.getByTestId('pathname')).toHaveTextContent('/change-impact');

    view.unmount();
    api.getMe.mockRejectedValue(new Error('no session'));
    renderApp('/change-impact');
    await signInForm();
    expect(screen.queryByTestId('cia-screen')).not.toBeInTheDocument();
  });
});
