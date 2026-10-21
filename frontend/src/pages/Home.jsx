import { useRef } from 'react';
import { motion } from 'framer-motion';
import { useNavigate } from 'react-router-dom';
import {
  ArrowRight,
  Building2,
  Database,
  Moon,
  ShieldCheck,
  Sparkles,
  Sun,
  Upload,
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { MODES } from '../context/AppContext';

// Keys come from MODES, which maps 1:1 to the backend workspace values, so a card
// can never advertise a workspace the API does not know. `tile: 'quiet'` renders the
// second variant of the same blue icon tile instead of introducing another colour.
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

const STARS = [
  { left: '5%', top: '12%', size: 2, delay: '0s', duration: '5.2s' },
  { left: '11%', top: '30%', size: 1.5, delay: '2.1s', duration: '6.4s' },
  { left: '17%', top: '7%', size: 2.5, delay: '1.4s', duration: '7.1s' },
  { left: '24%', top: '44%', size: 2, delay: '3.6s', duration: '5.8s' },
  { left: '29%', top: '18%', size: 1.5, delay: '0.7s', duration: '6.9s' },
  { left: '36%', top: '9%', size: 2, delay: '4.2s', duration: '5.4s' },
  { left: '43%', top: '35%', size: 1.5, delay: '2.8s', duration: '7.4s' },
  { left: '48%', top: '14%', size: 2.5, delay: '1.1s', duration: '6.1s' },
  { left: '55%', top: '47%', size: 2, delay: '3.2s', duration: '5.6s' },
  { left: '62%', top: '22%', size: 1.5, delay: '0.4s', duration: '7.8s' },
  { left: '69%', top: '8%', size: 2, delay: '4.6s', duration: '6.3s' },
  { left: '77%', top: '38%', size: 2.5, delay: '1.8s', duration: '5.9s' },
  { left: '84%', top: '16%', size: 1.5, delay: '3.9s', duration: '7.2s' },
  { left: '92%', top: '28%', size: 2, delay: '2.4s', duration: '6.6s' },
  { left: '96%', top: '6%', size: 1.5, delay: '0.9s', duration: '5.5s' },
];

const HIGHLIGHTS = [
  {
    icon: Database,
    title: 'Hybrid retrieval',
    body: 'Semantic vectors and lexical ranking are fused, then reranked, so exact terms and paraphrased questions reach the same passage.',
  },
  {
    icon: ShieldCheck,
    title: 'Cited, not invented',
    body: 'When the knowledge base holds no evidence for a question, the assistant says so instead of guessing.',
  },
  {
    icon: Sparkles,
    title: 'Every document type',
    body: 'PDFs, spreadsheets, text, archives, images and source code are parsed with their structure preserved.',
  },
];

const springHover = { type: 'spring', stiffness: 260, damping: 22 };

const Home = () => {
  const navigate = useNavigate();
  const { isAuthenticated, authLoading, user, theme, toggleTheme } = useAuth();
  const aboutRef = useRef(null);

  const openWorkspace = (workspace) => {
    if (isAuthenticated) {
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
    <div className="relative h-full overflow-y-auto">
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
        {STARS.map((star) => (
          <span
            key={`${star.left}-${star.top}`}
            className="hero-star"
            style={{
              left: star.left,
              top: star.top,
              width: star.size,
              height: star.size,
              animationDelay: star.delay,
              animationDuration: star.duration,
            }}
          />
        ))}
      </div>

      <section className="relative isolate flex min-h-screen flex-col">
        <header className="relative z-20 flex items-center justify-between gap-4 px-6 py-4 sm:px-8">
          <div className="flex items-center gap-3">
            <div className="querya-brand-gradient bg-gradient-to-br flex h-10 w-10 items-center justify-center rounded-xl">
              <Building2 className="h-5 w-5 text-white" />
            </div>
            <div className="leading-tight">
              <p className="text-base font-semibold tracking-tight text-white">Querya AI</p>
              <p className="micro-label">Enterprise Workspace</p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={scrollToAbout}
              className="hidden rounded-xl px-3 py-2 text-sm text-secondary-text transition-colors hover:text-white sm:block"
            >
              About
            </button>
            <button
              type="button"
              onClick={toggleTheme}
              className="ghost-btn flex h-9 w-9 items-center justify-center rounded-xl"
              title={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
            >
              {theme === 'dark' ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
            </button>
            {!authLoading && !isAuthenticated && (
              <button
                type="button"
                onClick={() => navigate('/login')}
                className="ghost-btn flex items-center gap-2 rounded-full px-4 py-2 text-sm"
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
                  className="hidden rounded-xl px-3 py-2 text-sm text-secondary-text transition-colors hover:text-white sm:block"
                >
                  Workspace
                </button>
                {user?.role === 'admin' && (
                  <button
                    type="button"
                    onClick={() => navigate('/admin')}
                    className="ghost-btn flex items-center gap-2 rounded-full px-4 py-2 text-sm"
                  >
                    <ShieldCheck className="h-4 w-4 text-glow" />
                    Admin
                  </button>
                )}
              </>
            )}
          </div>
        </header>

        <div className="relative z-10 mx-auto flex w-full max-w-5xl flex-1 flex-col items-center px-6 pb-24 pt-[clamp(40px,9vh,96px)]">
          <motion.p
            initial={{ opacity: 0, y: 14 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.6 }}
            className="micro-label mb-6 tracking-[0.32em]"
          >
            Search &middot; Understand &middot; Act
          </motion.p>

          <motion.h1
            initial={{ opacity: 0, y: 22 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.7, delay: 0.08, ease: [0.22, 1, 0.36, 1] }}
            className="text-center text-[clamp(32px,5.6vw,62px)] font-bold leading-[1.08] tracking-tight text-white"
          >
            Your company&apos;s knowledge,
            <br />
            <span className="querya-accent-gradient-text">in one place.</span>
          </motion.h1>

          <motion.p
            initial={{ opacity: 0, y: 18 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.7, delay: 0.2 }}
            className="mt-6 max-w-2xl text-center text-[15px] leading-relaxed text-secondary-text sm:text-base"
          >
            Querya AI helps you search, understand and act on your enterprise information with
            accurate, source-backed answers.
          </motion.p>

          <div className="mt-[clamp(36px,7vh,64px)] grid w-full gap-5 md:grid-cols-2">
            {WORKSPACES.map((workspace, index) => (
              <motion.div
                key={workspace.key}
                initial={{ opacity: 0, y: 26 }}
                animate={{ opacity: 1, y: 0 }}
                whileHover={{ y: -5, transition: springHover }}
                whileTap={{ scale: 0.995 }}
                transition={{ duration: 0.65, delay: 0.3 + index * 0.14, ease: [0.22, 1, 0.36, 1] }}
                className="hero-glass flex flex-col items-start gap-3 rounded-[22px] p-6 sm:p-7"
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
                <h2 className="text-lg font-semibold tracking-tight text-white">
                  {workspace.title}
                </h2>
                <p className="text-sm leading-relaxed text-secondary-text">{workspace.blurb}</p>
                <motion.button
                  type="button"
                  onClick={() => openWorkspace(workspace.key)}
                  whileHover={{ x: 3 }}
                  whileTap={{ scale: 0.97 }}
                  transition={springHover}
                  className="gradient-btn mt-3 flex items-center gap-2 rounded-full px-5 py-2.5 text-sm font-semibold"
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
        className="relative mx-auto w-full max-w-5xl px-6 pb-20"
      >
        <div className="hero-glass rounded-[22px] p-7 sm:p-9">
          <p className="micro-label mb-3">About Querya AI</p>
          <h2 className="text-xl font-semibold tracking-tight text-white">
            A retrieval-grounded assistant for enterprise documents
          </h2>
          <p className="mt-3 max-w-3xl text-sm leading-relaxed text-secondary-text">
            Querya AI indexes your corpus once, then answers each question from the passages it
            actually retrieved and cites the file, page or line range behind every claim — so an
            answer can be checked in seconds instead of taken on trust.
          </p>
          <div className="mt-7 grid gap-4 sm:grid-cols-3">
            {HIGHLIGHTS.map((item) => (
              <div key={item.title} className="glass-raised rounded-2xl p-4">
                <div className="mb-2 flex items-center gap-2">
                  <item.icon className="h-4 w-4 text-glow" />
                  <p className="text-sm font-semibold text-white">{item.title}</p>
                </div>
                <p className="text-xs leading-relaxed text-muted">{item.body}</p>
              </div>
            ))}
          </div>
        </div>

        <p className="mt-7 text-center text-[11px] text-muted">
          Workspaces require a signed-in account. Seeded development accounts are provisioned from{' '}
          <code className="font-mono text-glow/70">data/seed_users.json</code>.
        </p>
      </motion.section>
    </div>
  );
};

export default Home;
