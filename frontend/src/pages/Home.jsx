import { useRef } from 'react';
import { motion } from 'framer-motion';
import { useNavigate } from 'react-router-dom';
import {
  AlertTriangle,
  ArrowRight,
  Building2,
  Database,
  Layers,
  Moon,
  Network,
  ShieldCheck,
  Sun,
  Upload,
  Zap,
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { useApp, MODES } from '../context/AppContext';

// Keys come from MODES, which maps 1:1 to the backend workspace values, so a card
// can never advertise a workspace the API does not know. `tile: 'quiet'` renders the
// second variant of the same neutral icon tile instead of introducing another colour.
const WORKSPACES = [
  {
    key: MODES.COMPANY,
    icon: Building2,
    title: 'Knowledge Workspace',
    blurb:
      'Search policies, handbooks, reports and other enterprise documents with cited answers.',
    tile: 'primary',
  },
  {
    key: MODES.UPLOAD,
    icon: Upload,
    title: 'Document Workspace',
    blurb:
      'Upload your own files, then question, compare and summarise them in a space of their own.',
    tile: 'quiet',
  },
];

const HIGHLIGHTS = [
  {
    icon: Database,
    title: 'Hybrid Retrieval & Contextual Ranking',
    body: 'Combines dense semantic embeddings with sparse keyword retrieval using Reciprocal Rank Fusion (RRF), followed by cross-encoder reranking to improve relevance, preserve exact terminology, and surface contextually significant evidence.',
  },
  {
    icon: ShieldCheck,
    title: 'Evidence-First, Citation-Aware Answers',
    body: 'Every response is grounded in retrieved document passages, with source-level citations and available page or line references. When sufficient evidence is unavailable, Querya AI communicates uncertainty instead of presenting unsupported claims as facts.',
  },
  {
    icon: Layers,
    title: 'Multi-Source Knowledge Intelligence',
    body: 'Processes heterogeneous enterprise content, including PDFs, Word documents, spreadsheets, presentations, text files, source code, archives, and supported image-based documents, while preserving available structural and contextual information.',
  },
  {
    icon: AlertTriangle,
    title: 'Contextual Change & Risk Analysis',
    body: 'Evaluates proposed changes, hypothetical scenarios, and document-version differences to identify potential dependencies, operational impacts, security concerns, and evidence-backed risks.',
  },
  {
    icon: Zap,
    title: 'Optimized Retrieval & Responsive Generation',
    body: 'Uses reusable service clients, semantic response caching, and streaming generation to reduce redundant computation and improve response responsiveness without bypassing evidence retrieval on cache misses.',
  },
  {
    icon: Network,
    title: 'Enterprise-Ready Knowledge Access',
    body: 'Provides a unified interface for querying organizational knowledge, exploring supporting evidence, and understanding relationships across policies, projects, technical documentation, incidents, and operational records.',
  },
];

const springHover = { type: 'spring', stiffness: 260, damping: 22 };

const Home = () => {
  const navigate = useNavigate();
  const { isAuthenticated, authLoading, user, theme, toggleTheme } = useAuth();
  const { selectWorkspace } = useApp();
  const aboutRef = useRef(null);

  const openWorkspace = (workspace) => {
    if (isAuthenticated) {
      selectWorkspace(workspace);
      navigate(`/chat/${workspace}`);
      return;
    }
    // Sign-in returns to the workspace that was clicked.
    navigate('/login', { state: { from: { pathname: `/chat/${workspace}` } } });
  };

  const scrollToAbout = () => {
    aboutRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  };

  return (
    <div className="querya-home-screen relative h-full overflow-y-auto">
      {/* Night sky: a slow-drifting atmosphere wash and a scatter of small stars */}
      <div aria-hidden="true" className="pointer-events-none absolute inset-0 overflow-hidden">
        <div className="absolute left-1/2 top-[18%] h-[62vh] w-[112vw] -translate-x-1/2">
          <div
            className="hero-glow h-full w-full rounded-full"
            style={{
              background:
                'radial-gradient(ellipse 50% 50% at 50% 50%, rgb(var(--atmos-glow-rgb) / 0.34), transparent 70%)',
              filter: 'blur(46px)',
            }}
          />
        </div>
        <div className="absolute bottom-[-14%] left-1/2 h-[42vh] w-[86vw] -translate-x-1/2">
          <div
            className="hero-glow h-full w-full rounded-full"
            style={{
              animationDelay: '5s',
              background:
                'radial-gradient(ellipse 50% 50% at 50% 50%, rgb(var(--atmos-wash-rgb) / 0.30), transparent 72%)',
              filter: 'blur(52px)',
            }}
          />
        </div>
      </div>

      <section className="relative isolate flex min-h-screen flex-col">
        <header className="relative z-20 flex items-center justify-between gap-4 px-6 py-4 sm:px-8">
          <div className="flex items-center gap-3">
            <div className="querya-brand-gradient bg-gradient-to-br flex h-11 w-11 items-center justify-center rounded-xl">
              <Building2 className="h-5 w-5 text-white" />
            </div>
            <div className="leading-tight">
              <p className="text-[1.0625rem] font-semibold tracking-tight text-white">Querya AI</p>
              <p className="micro-label">Enterprise Workspace</p>
            </div>
          </div>

          <div className="flex items-center gap-2.5">
            <button
              type="button"
              onClick={scrollToAbout}
              className="hidden rounded-xl px-3.5 py-2 text-[0.9375rem] text-secondary-text transition-colors hover:text-white sm:block"
            >
              About
            </button>
            <button
              type="button"
              onClick={toggleTheme}
              className="ghost-btn flex h-10 w-10 items-center justify-center rounded-xl"
              title={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
            >
              {theme === 'dark' ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </button>
            {!authLoading && !isAuthenticated && (
              <button
                type="button"
                onClick={() => navigate('/login')}
                className="ghost-btn flex items-center gap-2 rounded-full px-4 py-2 text-[0.9375rem]"
              >
                <ShieldCheck className="h-4 w-4 text-glow" />
                Sign in
              </button>
            )}
            {isAuthenticated && (
              <>
                <button
                  type="button"
                  onClick={() => navigate('/workspaces')}
                  className="hidden rounded-xl px-3.5 py-2 text-[0.9375rem] text-secondary-text transition-colors hover:text-white sm:block"
                >
                  Workspace
                </button>
                <button
                  type="button"
                  onClick={() => navigate('/change-impact')}
                  className="hidden rounded-xl px-3.5 py-2 text-[0.9375rem] text-secondary-text transition-colors hover:text-white sm:block"
                >
                  Change Impact Analyzer
                </button>
                {user?.role === 'admin' && (
                  <button
                    type="button"
                    onClick={() => navigate('/admin')}
                    className="ghost-btn flex items-center gap-2 rounded-full px-4 py-2 text-[0.9375rem]"
                  >
                    <ShieldCheck className="h-4 w-4 text-glow" />
                    Admin
                  </button>
                )}
              </>
            )}
          </div>
        </header>

        <div className="relative z-10 mx-auto flex w-full max-w-6xl flex-1 flex-col items-center px-6 pb-24 pt-[clamp(40px,9vh,96px)]">
          <motion.p
            initial={{ opacity: 0, y: 14 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.6 }}
            className="micro-label mb-6 tracking-[0.26em]"
          >
            Search &middot; Understand &middot; Act
          </motion.p>

          <motion.h1
            initial={{ opacity: 0, y: 22 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.7, delay: 0.08, ease: [0.22, 1, 0.36, 1] }}
            className="text-center text-[clamp(2rem,5.2vw,3.625rem)] font-light leading-[1.08] tracking-[-0.045em] text-white/95"
          >
            Your company&apos;s knowledge,
            <br />
            <span className="querya-accent-gradient-text">in one place.</span>
          </motion.h1>

          <motion.p
            initial={{ opacity: 0, y: 18 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.7, delay: 0.2 }}
            className="mt-6 max-w-2xl text-center text-base leading-relaxed text-secondary-text sm:text-[1.0625rem]"
          >
            Querya AI helps you search, understand and act on your enterprise information with
            accurate, source-backed answers.
          </motion.p>

          <div className="mt-[clamp(36px,7vh,64px)] grid w-full gap-6 md:grid-cols-2">
            {WORKSPACES.map((workspace, index) => (
              <motion.div
                key={workspace.key}
                initial={{ opacity: 0, y: 26 }}
                animate={{ opacity: 1, y: 0 }}
                whileHover={{ y: -5, transition: springHover }}
                whileTap={{ scale: 0.995 }}
                transition={{ duration: 0.65, delay: 0.3 + index * 0.14, ease: [0.22, 1, 0.36, 1] }}
                className="hero-glass flex flex-col items-start gap-3.5 rounded-[22px] p-7 sm:p-8"
              >
                <span
                  className={
                    workspace.tile === 'primary'
                      ? 'querya-mode-icon-tile flex h-12 w-12 items-center justify-center rounded-2xl'
                      : 'glass-raised flex h-12 w-12 items-center justify-center rounded-2xl border-glow/25'
                  }
                >
                  <workspace.icon
                    className={
                      workspace.tile === 'primary'
                        ? 'querya-mode-icon h-5 w-5'
                        : 'h-5 w-5 text-glow'
                    }
                  />
                </span>
                <h2 className="text-[1.375rem] font-semibold tracking-tight text-white">
                  {workspace.title}
                </h2>
                <p className="text-[0.9375rem] leading-relaxed text-secondary-text">{workspace.blurb}</p>
                <motion.button
                  type="button"
                  onClick={() => openWorkspace(workspace.key)}
                  whileHover={{ x: 3 }}
                  whileTap={{ scale: 0.97 }}
                  transition={springHover}
                  className="gradient-btn mt-3 flex items-center gap-2 rounded-full px-6 py-3 text-[0.9375rem] font-semibold"
                >
                  Open Workspace
                  <ArrowRight className="h-4 w-4" />
                </motion.button>
              </motion.div>
            ))}
          </div>
        </div>
      </section>

      {/* About Querya AI */}
      <motion.section
        ref={aboutRef}
        initial={{ opacity: 0, y: 26 }}
        whileInView={{ opacity: 1, y: 0 }}
        viewport={{ once: true, margin: '-80px' }}
        transition={{ duration: 0.7 }}
        className="relative mx-auto w-full max-w-6xl px-6 pb-20"
      >
        <div className="hero-glass rounded-[22px] p-8 sm:p-10">
          <p className="micro-label mb-3">About Querya AI</p>
          <h2 className="text-[1.375rem] sm:text-2xl font-semibold tracking-tight text-white">
            Enterprise Intelligence, Grounded in Evidence
          </h2>
          <p className="mt-3 max-w-3xl text-[0.9375rem] sm:text-base leading-relaxed text-secondary-text">
            Querya AI transforms complex enterprise knowledge into actionable intelligence through
            a retrieval-augmented generation framework engineered for accuracy, traceability, and
            contextual understanding. It connects heterogeneous organizational data, retrieves the
            most relevant evidence, and generates responses that remain anchored to verifiable
            source material.
          </p>
          <div className="mt-8 grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
            {HIGHLIGHTS.map((item) => (
              <div key={item.title} className="glass-raised rounded-2xl p-5">
                <div className="mb-2.5 flex items-center gap-2.5">
                  <item.icon className="h-4 w-4 shrink-0 text-glow" />
                  <p className="text-[1.0625rem] font-semibold text-white leading-snug">{item.title}</p>
                </div>
                <p className="text-sm leading-relaxed text-muted">{item.body}</p>
              </div>
            ))}
          </div>
        </div>

        <p className="mt-7 text-center text-[0.8125rem] text-muted">
          Workspaces require a signed-in account. Seeded development accounts are provisioned from{' '}
          <code className="font-mono text-glow/70">data/seed_users.json</code>.
        </p>
      </motion.section>
    </div>
  );
};

export default Home;
