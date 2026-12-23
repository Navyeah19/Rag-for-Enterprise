import { describe, it, expect, vi } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import About from '../About';
import Header from '../../components/Header';

vi.mock('../../services/api', () => ({
  checkHealth: vi.fn().mockResolvedValue({ status: 'ok' }),
}));

const auth = vi.hoisted(() => ({ value: {} }));

vi.mock('../../context/AuthContext', () => ({
  useAuth: () => auth.value,
}));

const renderAbout = () =>
  render(
    <MemoryRouter initialEntries={['/about']}>
      <Routes>
        <Route path="/about" element={<About />} />
        <Route path="/workspaces" element={<div>workspace-home</div>} />
        <Route path="/change-impact" element={<div>change-impact-page</div>} />
      </Routes>
    </MemoryRouter>
  );

describe('About page', () => {
  it('describes the workspace and how answers are grounded', () => {
    auth.value = {
      user: { name: 'System Administrator', role: 'admin' },
      logout: vi.fn(),
      theme: 'dark',
      toggleTheme: vi.fn(),
    };

    renderAbout();

    expect(screen.getByRole('heading', { name: 'About Querya' })).toBeInTheDocument();
    expect(screen.getByText(/search, understand, and act on enterprise knowledge/i)).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'What you can do' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'How an answer is grounded' })).toBeInTheDocument();
  });

  it('opens the workspace from the Explore Workspace action', async () => {
    auth.value = {
      user: { name: 'System Administrator', role: 'admin' },
      logout: vi.fn(),
      theme: 'dark',
      toggleTheme: vi.fn(),
    };

    renderAbout();
    await userEvent.click(screen.getByRole('button', { name: /explore workspace/i }));

    expect(screen.getByText('workspace-home')).toBeInTheDocument();
  });

  it('slides between process cards and expands and collapses the selected card', async () => {
    auth.value = {
      user: { name: 'System Administrator', role: 'admin' },
      logout: vi.fn(),
      theme: 'dark',
      toggleTheme: vi.fn(),
    };

    renderAbout();
    expect(screen.getByRole('heading', { name: 'Ask' })).toBeInTheDocument();
    await userEvent.click(screen.getByRole('button', { name: 'Next process card' }));
    expect(await screen.findByRole('heading', { name: 'Retrieve' })).toBeInTheDocument();

    const card = screen.getByRole('button', { name: /click to expand/i });
    await userEvent.click(card);
    expect(card).toHaveAttribute('aria-expanded', 'true');
    expect(screen.getByText(/dense semantic search and sparse keyword retrieval/i)).toBeInTheDocument();

    await userEvent.click(card);
    expect(card).toHaveAttribute('aria-expanded', 'false');
  });

  it('keeps all capability cards in one row and expands a tapped card horizontally', async () => {
    auth.value = {
      user: { name: 'System Administrator', role: 'admin' },
      logout: vi.fn(),
      theme: 'dark',
      toggleTheme: vi.fn(),
    };

    renderAbout();
    const recordsCard = screen.getByRole('button', { name: /Structured record lookups/i });
    expect(screen.getByRole('region', { name: 'Querya capabilities' }).querySelectorAll('.about-capability-card')).toHaveLength(4);
    await userEvent.click(recordsCard);
    expect(recordsCard).toHaveClass('is-expanded');
    expect(recordsCard).toHaveAttribute('aria-expanded', 'true');
  });

  it('keeps the selected capability expanded after tapping it', async () => {
    auth.value = {
      user: { name: 'System Administrator', role: 'admin' },
      logout: vi.fn(),
      theme: 'dark',
      toggleTheme: vi.fn(),
    };

    renderAbout();
    const card = screen.getByRole('button', { name: /Evidence-grounded answers/i });
    await userEvent.click(card);
    await waitFor(() => expect(card).toHaveAttribute('aria-expanded', 'true'));
    await userEvent.click(card);
    expect(card).toHaveAttribute('aria-expanded', 'false');
  });

  it('restores document scrolling so the full page is reachable', () => {
    auth.value = {
      user: { name: 'System Administrator', role: 'admin' },
      logout: vi.fn(),
      theme: 'dark',
      toggleTheme: vi.fn(),
    };

    const { unmount } = renderAbout();
    const appRoot = document.getElementById('root');

    expect(document.documentElement).toHaveClass('document-scroll');
    expect(document.body).toHaveClass('document-scroll');
    if (appRoot) expect(appRoot).toHaveClass('document-scroll');

    unmount();
    expect(document.documentElement).not.toHaveClass('document-scroll');
    expect(document.body).not.toHaveClass('document-scroll');
    if (appRoot) expect(appRoot).not.toHaveClass('document-scroll');
  });
});

describe('Header About tab', () => {
  it('navigates to the About page', async () => {
    auth.value = {
      user: { name: 'System Administrator', role: 'admin' },
      logout: vi.fn(),
      theme: 'dark',
      toggleTheme: vi.fn(),
    };

    render(
      <MemoryRouter initialEntries={['/chat/enterprise']}>
        <Routes>
          <Route path="/chat/enterprise" element={<Header workspace="enterprise" onBack={vi.fn()} />} />
          <Route path="/about" element={<div>about-page</div>} />
        </Routes>
      </MemoryRouter>
    );

    await userEvent.click(screen.getByRole('button', { name: /about/i }));

    expect(screen.getByText('about-page')).toBeInTheDocument();
  });
});
