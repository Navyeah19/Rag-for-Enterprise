import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Routes, Route, useLocation, useParams } from 'react-router-dom';
import Home from '../Home';

const auth = vi.hoisted(() => ({ value: {} }));

vi.mock('../../context/AuthContext', () => ({
  useAuth: () => auth.value,
}));

const SignInPage = () => {
  const { state } = useLocation();
  return <div>sign-in return:{state?.from?.pathname ?? 'none'}</div>;
};

const ChatPage = () => <div>chat:{useParams().mode}</div>;

const renderHome = (initialPath = '/') =>
  render(
    <MemoryRouter initialEntries={[initialPath]}>
      <Routes>
        <Route path="/" element={<Home />} />
        <Route path="/login" element={<SignInPage />} />
        <Route path="/chat/:mode" element={<ChatPage />} />
      </Routes>
    </MemoryRouter>
  );

const authValue = (overrides) => ({
  isAuthenticated: false,
  authLoading: false,
  user: null,
  theme: 'dark',
  toggleTheme: vi.fn(),
  ...overrides,
});

const openButtons = () => screen.getAllByRole('button', { name: /open workspace/i });

describe('Landing page', () => {
  beforeEach(() => {
    auth.value = authValue();
  });

  it('offers exactly the two real workspaces and an about section', () => {
    renderHome();

    expect(openButtons()).toHaveLength(2);
    expect(
      screen.getByRole('heading', { name: 'Knowledge Workspace', level: 2 })
    ).toBeInTheDocument();
    expect(
      screen.getByRole('heading', { name: 'Document Workspace', level: 2 })
    ).toBeInTheDocument();
    expect(screen.getByText(/About Querya AI/i)).toBeInTheDocument();
  });

  it('opens a workspace directly for a signed-in user', async () => {
    const user = userEvent.setup();
    auth.value = authValue({
      isAuthenticated: true,
      user: { name: 'Admin', role: 'member' },
    });

    renderHome();
    await user.click(openButtons()[0]);

    expect(screen.getByText('chat:enterprise')).toBeInTheDocument();
  });

  it('sends a signed-out visitor to sign-in and returns them to the chosen workspace', async () => {
    const user = userEvent.setup();
    renderHome();
    await user.click(openButtons()[1]);

    expect(screen.getByText('sign-in return:/chat/upload')).toBeInTheDocument();
  });

  it('shows the workspace and admin entries once signed in', () => {
    auth.value = authValue({
      isAuthenticated: true,
      user: { name: 'Admin', role: 'admin' },
    });

    renderHome();
    expect(screen.getByRole('button', { name: 'Workspace' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Admin' })).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Sign in' })).not.toBeInTheDocument();
  });
});
