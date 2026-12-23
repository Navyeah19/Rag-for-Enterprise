import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { motion } from 'framer-motion';
import {
  ArrowRight,
  Boxes,
  Building2,
  GitCompareArrows,
  Info,
  LogOut,
  Moon,
  ShieldCheck,
  Sun,
  Upload,
} from 'lucide-react';
import toast from 'react-hot-toast';
import { useApp, MODES } from '../context/AppContext';
import { useAuth } from '../context/AuthContext';
import { listWorkspaces } from '../services/api';

const PRIMARY_WORKSPACES = [
  {
    key: MODES.COMPANY,
    icon: Building2,
    title: 'Knowledge Workspace',
    description:
      'Search policies, handbooks, reports and other enterprise documents with cited answers.',
    tile: 'primary',
  },
  {
    key: MODES.UPLOAD,
    icon: Upload,
    title: 'Document Workspace',
    description:
      'Upload your own files, then question, compare and summarise them in a space of their own.',
    tile: 'quiet',
  },
];

const Landing = () => {
  const navigate = useNavigate();
  const { selectWorkspace } = useApp();
  const { user, logout, theme, toggleTheme } = useAuth();
  const [extraWorkspaces, setExtraWorkspaces] = useState([]);

  useEffect(() => {
    const roots = [document.documentElement, document.body, document.getElementById('root')].filter(Boolean);
    roots.forEach((element) => element.classList.add('document-scroll'));
    return () => roots.forEach((element) => element.classList.remove('document-scroll'));
  }, []);

  useEffect(() => {
    let cancelled = false;
    listWorkspaces()
      .then((workspaces) => {
        if (cancelled) return;
        setExtraWorkspaces(
          (workspaces || []).filter(
            (w) => w.name !== MODES.COMPANY && w.name !== MODES.UPLOAD
          )
        );
      })
      .catch(() => {
        // Extra workspaces load is best-effort; the two primary workspaces always remain available.
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const handleOpenWorkspace = (workspaceKey) => {
    selectWorkspace(workspaceKey);
    navigate(`/chat/${encodeURIComponent(workspaceKey)}`);
  };

  const handleLogout = async () => {
    await logout();
    toast.success('Signed out');
    navigate('/login');
  };

  return (
    <div className="landing-screen relative min-h-screen flex flex-col">
      <div aria-hidden="true" className="landing-atmosphere pointer-events-none fixed inset-0" />

      {/* Top Navigation */}
      <header className="relative z-20 flex flex-wrap items-center justify-between gap-4 px-6 py-4 sm:px-8 lg:px-10">
        <div className="flex items-center gap-3">
          <div className="querya-brand-gradient bg-gradient-to-br flex h-11 w-11 items-center justify-center rounded-xl">
            <Building2 className="h-5 w-5 text-white" />
          </div>
          <div className="leading-tight">
            <p className="text-[1.0625rem] font-semibold tracking-tight text-white">Querya AI</p>
            <p className="micro-label">Enterprise Workspace</p>
          </div>
        </div>

        <nav className="flex flex-wrap items-center gap-2 sm:gap-2.5" aria-label="Primary navigation">
          <button
            type="button"
            onClick={() => navigate('/about')}
            className="ghost-btn flex items-center gap-1.5 rounded-xl px-3.5 py-2 text-sm font-medium"
            title="About Querya"
          >
            <Info className="h-4 w-4 text-glow" />
            <span>About</span>
          </button>
          <button
            type="button"
            onClick={() => navigate('/change-impact')}
            className="ghost-btn flex items-center gap-1.5 rounded-xl px-3.5 py-2 text-sm font-medium"
            title="Change Impact Analyzer"
          >
            <GitCompareArrows className="h-4 w-4 text-primary" />
            <span>Change Impact Analyzer</span>
          </button>
          {user?.role === 'admin' && (
            <button
              type="button"
              onClick={() => navigate('/admin')}
              className="ghost-btn flex items-center gap-1.5 rounded-xl px-3.5 py-2 text-sm font-medium"
              title="Admin dashboard"
            >
              <ShieldCheck className="h-4 w-4 text-glow" />
              <span>Admin</span>
            </button>
          )}
          <button
            type="button"
            onClick={toggleTheme}
            className="ghost-btn flex h-10 w-10 items-center justify-center rounded-xl"
            title={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
            aria-label={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
          >
            {theme === 'dark' ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
          </button>
          {user && (
            <div className="glass-raised hidden sm:flex items-center gap-2.5 rounded-xl px-3.5 py-1.5">
              <div className="querya-brand-gradient flex h-7 w-7 items-center justify-center rounded-full">
                <span className="text-[0.8125rem] font-bold text-white">
                  {(user.name || user.email || '?').charAt(0).toUpperCase()}
                </span>
              </div>
              <div className="leading-tight">
                <p className="text-sm font-medium text-white">{user.name || user.email}</p>
                {user.role && <p className="text-[0.8125rem] capitalize text-muted">{user.role}</p>}
              </div>
            </div>
          )}
          <button
            type="button"
            onClick={handleLogout}
            className="ghost-btn flex h-10 w-10 items-center justify-center rounded-xl hover:!text-error hover:!border-error/40"
            title="Sign out"
            aria-label="Sign out"
          >
            <LogOut className="h-4 w-4" />
          </button>
        </nav>
      </header>

      {/* Main Workspace Selection Content */}
      <main className="relative z-10 mx-auto flex w-full max-w-6xl flex-1 flex-col items-center justify-center px-6 pb-20 pt-[clamp(2rem,8vh,5rem)]">
        <motion.p
          initial={{ opacity: 0, y: 10 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.35 }}
          className="micro-label mb-5 tracking-[0.26em]"
        >
          Search &middot; Understand &middot; Act
        </motion.p>

        <motion.h1
          initial={{ opacity: 0, y: 14 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.4, ease: [0.22, 1, 0.36, 1] }}
          className="text-center font-sans text-[clamp(2rem,4.6vw,3.5rem)] font-light leading-[1.1] tracking-[-0.04em] text-white/95"
        >
          Your company&apos;s knowledge,
          <br />
          <span className="querya-accent-gradient-text">in one place.</span>
        </motion.h1>

        <motion.p
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.4, delay: 0.06 }}
          className="mt-5 max-w-2xl text-center text-base leading-relaxed text-secondary-text sm:text-[1.0625rem]"
        >
          Querya AI helps you search, understand and act on your enterprise information with
          accurate, source-backed answers.
        </motion.p>

        <div className="mt-[clamp(2.25rem,6vh,4rem)] grid w-full max-w-5xl gap-6 md:grid-cols-2">
          {PRIMARY_WORKSPACES.map((ws) => {
            const Icon = ws.icon;
            return (
              <section
                key={ws.key}
                aria-labelledby={`workspace-card-${ws.key}`}
                className="hero-glass flex flex-col items-start gap-4 rounded-[22px] p-7 sm:p-9"
              >
                <span
                  className={
                    ws.tile === 'primary'
                      ? 'querya-mode-icon-tile flex h-12 w-12 items-center justify-center rounded-2xl'
                      : 'glass-raised flex h-12 w-12 items-center justify-center rounded-2xl border-glow/25'
                  }
                >
                  <Icon
                    className={
                      ws.tile === 'primary'
                        ? 'querya-mode-icon h-5 w-5'
                        : 'h-5 w-5 text-glow'
                    }
                  />
                </span>
                <div className="space-y-2">
                  <h2
                    id={`workspace-card-${ws.key}`}
                    className="text-[1.375rem] font-semibold tracking-tight text-white"
                  >
                    {ws.title}
                  </h2>
                  <p className="text-[0.9375rem] leading-relaxed text-secondary-text">
                    {ws.description}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={() => handleOpenWorkspace(ws.key)}
                  data-testid={`open-workspace-${ws.key}`}
                  className="gradient-btn mt-auto inline-flex items-center gap-2 rounded-full px-6 py-3 text-[0.9375rem] font-semibold"
                >
                  Open Workspace
                  <ArrowRight className="h-4 w-4" />
                </button>
              </section>
            );
          })}
        </div>

        {extraWorkspaces.length > 0 && (
          <section
            aria-labelledby="additional-workspaces-heading"
            className="mt-12 w-full max-w-5xl space-y-4"
          >
            <h2
              id="additional-workspaces-heading"
              className="micro-label text-center"
            >
              Additional workspaces
            </h2>
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
              {extraWorkspaces.map((ws) => (
                <div
                  key={ws.name}
                  className="glass-raised flex flex-col gap-3 rounded-2xl p-5"
                >
                  <div className="flex items-center gap-2.5">
                    <Boxes className="h-4 w-4 shrink-0 text-glow" />
                    <p className="truncate text-[1.0625rem] font-medium text-white">
                      {ws.display_name || ws.name}
                    </p>
                  </div>
                  <p className="text-sm text-muted leading-relaxed">
                    {ws.description || 'Custom enterprise workspace.'}
                  </p>
                  <button
                    type="button"
                    onClick={() => handleOpenWorkspace(ws.name)}
                    className="ghost-btn mt-auto inline-flex w-fit items-center gap-1.5 rounded-full px-4 py-2 text-sm font-medium"
                  >
                    Open Workspace
                    <ArrowRight className="h-3.5 w-3.5" />
                  </button>
                </div>
              ))}
            </div>
          </section>
        )}
      </main>
    </div>
  );
};

export default Landing;
