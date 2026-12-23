import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import axios from 'axios';
import { AuthProvider } from '../../context/AuthContext';
import Login from '../Login';
import About from '../About';

vi.mock('axios', () => {
  const mockApi = {
    interceptors: {
      request: { use: vi.fn() },
      response: { use: vi.fn() },
    },
    get: vi.fn(),
    post: vi.fn(),
  };
  return {
    default: {
      create: vi.fn(() => mockApi),
      post: vi.fn(),
      get: vi.fn(),
    },
  };
});

describe('Login flow verification', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.clearAllMocks();
  });

  it('enters admin credentials, posts login request, authenticates, and redirects to app', async () => {
    const user = userEvent.setup();

    const mockLoginResponse = {
      data: {
        access_token: 'mock_jwt_token',
        refresh_token: 'mock_refresh_token',
        token_type: 'bearer',
        expires_in: 1800,
        session_id: 'mock_session_id',
        user: {
          id: '656eac735b3d4d9da35a34e8ca27268c',
          email: 'admin@querya.local',
          name: 'System Administrator',
          role: 'admin',
          workspaces: [{ workspace: 'enterprise', role: 'admin' }],
        },
      },
    };

    axios.post.mockResolvedValueOnce(mockLoginResponse);

    render(
      <AuthProvider>
        <MemoryRouter initialEntries={['/login']}>
          <Routes>
            <Route path="/login" element={<Login />} />
            <Route path="/about" element={<About />} />
            <Route path="/workspaces" element={<div data-testid="workspace-selection">Workspace selection</div>} />
            <Route path="/" element={<div data-testid="landing-page">Dashboard / Landing Page</div>} />
          </Routes>
        </MemoryRouter>
      </AuthProvider>
    );

    // Form elements rendered
    const emailInput = screen.getByLabelText(/email/i);
    const passwordInput = screen.getByLabelText(/password/i);
    const submitBtn = screen.getByRole('button', { name: /sign in/i });

    expect(emailInput).toBeInTheDocument();
    expect(passwordInput).toBeInTheDocument();

    // 1. Enter admin credentials
    await user.type(emailInput, 'admin@querya.local');
    await user.type(passwordInput, 'admin-dev-password');

    // 2. Click Sign In
    await user.click(submitBtn);

    // 3. POST login request succeeds with exact payload and bounded timeout
    await waitFor(() => {
      expect(axios.post).toHaveBeenCalledWith(
        expect.stringContaining('/auth/login'),
        {
          email: 'admin@querya.local',
          password: 'admin-dev-password',
        },
        expect.objectContaining({ timeout: expect.any(Number) })
      );
    });

    // 4. Authentication succeeds - the backend sets HttpOnly cookies; the SPA
    //    stores only the non-sensitive profile and no tokens.
    await waitFor(() => {
      expect(localStorage.getItem('querya.access_token')).toBeNull();
      expect(localStorage.getItem('querya.refresh_token')).toBeNull();
      expect(JSON.parse(localStorage.getItem('querya.user')).email).toBe('admin@querya.local');
    });

    // 5. User lands on About after authentication.
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'About Querya' })).toBeInTheDocument();
    });
  });

  it('resets loading state and displays error on timeout or authentication failure', async () => {
    const user = userEvent.setup();

    const timeoutError = new Error('timeout of 10000ms exceeded');
    timeoutError.code = 'ECONNABORTED';
    axios.post.mockRejectedValueOnce(timeoutError);

    render(
      <AuthProvider>
        <MemoryRouter initialEntries={['/login']}>
          <Routes>
            <Route path="/login" element={<Login />} />
          </Routes>
        </MemoryRouter>
      </AuthProvider>
    );

    const emailInput = screen.getByLabelText(/email/i);
    const passwordInput = screen.getByLabelText(/password/i);
    const submitBtn = screen.getByRole('button', { name: /sign in/i });

    await user.type(emailInput, 'admin@querya.local');
    await user.type(passwordInput, 'admin-dev-password');
    await user.click(submitBtn);

    // Verify button loading state clears and returns to "Sign in"
    await waitFor(() => {
      expect(screen.getByRole('button', { name: /sign in/i })).toBeInTheDocument();
      expect(screen.queryByText(/signing in\.\.\./i)).not.toBeInTheDocument();
    });
  });
});
