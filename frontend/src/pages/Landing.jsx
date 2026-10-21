import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { motion } from 'framer-motion';
import {
  Building2,
  Upload,
  Shield,
  Database,
  Lock,
  Clock,
  LogOut,
  ShieldCheck,
  Boxes,
  Mic,
  Send,
  Search,
  ArrowRight,
  Moon,
  Sun,
} from 'lucide-react';
import toast from 'react-hot-toast';
import { useApp, MODES } from '../context/AppContext';
import { useAuth } from '../context/AuthContext';
import { listWorkspaces } from '../services/api';

const QuickActionButton = ({ title, description, delay, onClick }) => (
  <motion.button
    initial={{ opacity: 0, y: 20 }}
    animate={{ opacity: 1, y: 0 }}
    transition={{ duration: 0.6, delay }}
    whileHover={{ scale: 1.02, y: -2 }}
    whileTap={{ scale: 0.98 }}
    onClick={onClick}
    className="group relative flex min-h-[56px] items-center gap-4 rounded-[20px] border border-sky-200/[0.10] bg-slate-900/55 px-5 py-3 text-left text-sm text-slate-200 shadow-[inset_0_1px_0_rgba(255,255,255,0.035)] backdrop-blur-md transition-all duration-300 hover:-translate-y-0.5 hover:border-sky-200/20 hover:bg-slate-800/65"
  >
    <span className="min-w-0 flex-1 truncate font-medium">{title}</span>
    <span className="sr-only">{description}</span>
    <ArrowRight className="h-4 w-4 shrink-0 text-sky-200/70 transition-transform group-hover:translate-x-1 group-hover:text-sky-100" />
  </motion.button>
);

const Landing = () => {
  const navigate = useNavigate();
  const { selectWorkspace } = useApp();
  const { user, logout, theme, toggleTheme } = useAuth();
  const [extraWorkspaces, setExtraWorkspaces] = useState([]);
  const [searchQuery, setSearchQuery] = useState('');

  useEffect(() => {
    listWorkspaces()
      .then((workspaces) => {
        setExtraWorkspaces(
          (workspaces || []).filter(
            (w) => w.name !== MODES.COMPANY && w.name !== MODES.UPLOAD
          )
        );
      })
      .catch(() => {
        // Workspaces load is best-effort; the two default modes still work.
      });
  }, []);

  const handleSelect = (workspace) => {
    selectWorkspace(workspace);
    navigate(`/chat/${workspace}`);
  };

  const handleLogout = async () => {
    await logout();
    toast.success('Signed out');
    navigate('/login');
  };

  const handleSearch = (e) => {
    e.preventDefault();
    if (searchQuery.trim()) {
      selectWorkspace(MODES.COMPANY);
      navigate(`/chat/${MODES.COMPANY}`, { state: { initialQuery: searchQuery.trim() } });
    }
  };

  return (
    <div className="landing-screen relative flex h-screen min-h-[700px] flex-col overflow-hidden bg-[#0b0e13]">
      <svg aria-hidden="true" viewBox="0 0 1600 850" preserveAspectRatio="none" className="landing-celestial-scene pointer-events-none absolute inset-0 h-full w-full">
        <defs>
          <radialGradient id="landing-sky" cx="50%" cy="38%" r="72%"><stop stopColor="#101c26" stopOpacity="0.40" /><stop offset="100%" stopColor="#0b0d10" stopOpacity="0" /></radialGradient>
          <linearGradient id="landing-planet" x1="0" y1="0" x2="0" y2="1"><stop stopColor="#14252f" stopOpacity="0.68" /><stop offset="50%" stopColor="#0d1822" stopOpacity="0.76" /><stop offset="100%" stopColor="#0a0d12" stopOpacity="0.22" /></linearGradient>
          <linearGradient id="landing-horizon" x1="0" x2="1"><stop stopColor="#64899c" stopOpacity="0.08" /><stop offset="42%" stopColor="#a3c9da" stopOpacity="0.54" /><stop offset="49%" stopColor="#59c2e4" stopOpacity="0.96" /><stop offset="51%" stopColor="#e2f7fd" /><stop offset="58%" stopColor="#a3c9da" stopOpacity="0.54" /><stop offset="100%" stopColor="#64899c" stopOpacity="0.08" /></linearGradient>
          <linearGradient id="landing-beam" x1="0" x2="0" y1="0" y2="1"><stop stopColor="#3fb2d8" stopOpacity="0" /><stop offset="100%" stopColor="#cdeef9" stopOpacity="0.86" /></linearGradient>
          <radialGradient id="landing-sun"><stop stopColor="#eaf9ff" /><stop offset="20%" stopColor="#7fd4ec" stopOpacity="0.88" /><stop offset="100%" stopColor="#2b9cc4" stopOpacity="0" /></radialGradient>
          <filter id="landing-horizon-glow" x="-15%" y="-200%" width="130%" height="500%"><feGaussianBlur stdDeviation="12" /></filter>
          <filter id="landing-sun-glow" x="-250%" y="-250%" width="600%" height="600%"><feGaussianBlur stdDeviation="22" /></filter>
        </defs>
        <ellipse cx="800" cy="270" rx="930" ry="500" fill="url(#landing-sky)" />
        <path d="M0 330 Q800 170 1600 330 L1600 850 L0 850 Z" fill="url(#landing-planet)" />
        <path d="M0 330 Q800 170 1600 330" fill="none" stroke="#7fb4cc" strokeOpacity="0.40" strokeWidth="18" filter="url(#landing-horizon-glow)" />
        <path d="M0 330 Q800 170 1600 330" fill="none" stroke="url(#landing-horizon)" strokeWidth="2" />
        <path d="M800 0 L800 250" stroke="url(#landing-beam)" strokeWidth="2" />
        <path d="M800 20 L800 250" stroke="#3fb2d8" strokeOpacity="0.10" strokeWidth="16" filter="url(#landing-sun-glow)" />
        <ellipse cx="800" cy="250" rx="82" ry="19" fill="#46b7dc" fillOpacity="0.52" filter="url(#landing-horizon-glow)" />
        <ellipse cx="800" cy="250" rx="38" ry="20" fill="url(#landing-sun)" />
        <path d="M763 250 Q800 239 837 250 Q800 258 763 250Z" fill="#e6f8fe" />
        <g fill="#c3d0de" opacity="0.30"><circle cx="102" cy="120" r="1" /><circle cx="252" cy="195" r="0.9" /><circle cx="369" cy="92" r="1" /><circle cx="520" cy="172" r="0.8" /><circle cx="672" cy="128" r="0.9" /><circle cx="928" cy="146" r="0.8" /><circle cx="1068" cy="95" r="1" /><circle cx="1208" cy="188" r="0.9" /><circle cx="1386" cy="118" r="0.8" /><circle cx="1500" cy="203" r="1" /></g>
        <g fill="none" stroke="#507394" strokeOpacity="0.07"><path d="M0 365 Q800 158 1600 365" /><path d="M0 425 Q800 235 1600 425" /><path d="M0 490 Q800 318 1600 490" /></g>
      </svg>      {/* Header */}
      <div className="absolute top-0 inset-x-0 flex items-center justify-between px-5 py-3 z-20 border-b border-white/[0.025] bg-slate-950/10 backdrop-blur-sm">
        <div className="flex items-center gap-3">
          <div className="w-6 h-6 rounded-lg bg-cyan-400/20 flex items-center justify-center border border-cyan-400/30">
            <div className="w-3 h-3 rounded-sm bg-cyan-400"></div>
          </div>
          <span className="text-sm font-medium text-white/90">Enterprise Workspace</span>
          <div className="flex items-center gap-1">
            <div className="w-2 h-2 rounded-full bg-green-400"></div>
            <span className="text-xs text-green-400">Connected</span>
          </div>
        </div>
        
        <div className="flex items-center gap-3">
          {user?.role === 'admin' && (
            <button
              onClick={() => navigate('/admin')}
              className="flex items-center gap-2 px-3 py-1.5 rounded-lg text-xs text-white/80 bg-white/[0.05] border border-white/10 hover:border-white/20 transition-colors"
            >
              <ShieldCheck className="w-3.5 h-3.5" />
              Admin
            </button>
          )}
          <button
            type="button"
            onClick={toggleTheme}
            className="flex h-9 w-9 items-center justify-center rounded-xl border border-white/[0.08] bg-white/[0.035] text-white/75 transition hover:bg-white/[0.08]"
            title={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
          >
            {theme === 'dark' ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
          </button>
          <div className="flex items-center gap-2">
            <div className="w-8 h-8 rounded-full bg-gradient-to-br from-cyan-400 to-blue-500 flex items-center justify-center text-xs font-bold text-white">
              {user ? (user.name || user.email || '?').charAt(0).toUpperCase() : 'S'}
            </div>
            <span className="text-sm text-white/90">{user ? user.name || 'System Administrator' : 'System Administrator'}</span>
          </div>
          <button
            type="button"
            onClick={handleLogout}
            className="flex h-9 w-9 items-center justify-center rounded-xl border border-white/[0.08] bg-white/[0.035] text-white/75 transition hover:bg-white/[0.08]"
            title="Sign out"
          >
            <LogOut className="h-4 w-4" />
          </button>
        </div>
      </div>

      {/* Main Content */}
      <div className="relative z-10 flex flex-1 flex-col items-center justify-start px-6 pt-[clamp(235px,36vh,320px)] pb-24">
        <motion.div
          initial={{ opacity: 0, y: 30 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.8 }}
          className="mb-8 w-full max-w-6xl text-center"
        >
          <h1 className="font-serif text-[clamp(26px,2.2vw,38px)] font-normal italic leading-tight tracking-tight text-white/90 lg:whitespace-nowrap">
            <span className="font-normal">AI-powered space to </span>
            <span className="font-normal text-cyan-200">
              search, understand,
            </span>
            <span className="font-normal"> and act on enterprise knowledge.</span>
          </h1>
        </motion.div>

        {/* Quick Actions */}
        <motion.div
          initial={{ opacity: 0, y: 20 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.6, delay: 0.3 }}
          className="grid w-full max-w-[824px] grid-cols-1 gap-3 md:grid-cols-2"
        >
          <QuickActionButton
            title="What is our company leave policy?"
            description="Enterprise knowledge search"
            delay={0.4}
            onClick={() => handleSelect(MODES.COMPANY)}
          />
          <QuickActionButton
            title="Summarize the employee handbook"
            description="Document analysis"
            delay={0.5}
            onClick={() => handleSelect(MODES.COMPANY)}
          />
          <QuickActionButton
            title="What are the security guidelines?"
            description="Policy information"
            delay={0.6}
            onClick={() => handleSelect(MODES.COMPANY)}
          />
          <QuickActionButton
            title="List key project milestones"
            description="Project tracking"
            delay={0.7}
            onClick={() => handleSelect(MODES.COMPANY)}
          />
        </motion.div>

        {/* Search Bar */}
        <motion.form
          onSubmit={handleSearch}
          initial={{ opacity: 0, y: 20 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.6, delay: 0.8 }}
          className="relative mt-[clamp(72px,12vh,120px)] w-[min(80vw,1280px)] max-w-full"
        >
          <div className="relative group">
            <input
              type="text"
              placeholder="Ask about enterprise documents..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="h-[68px] w-full rounded-full border border-sky-100/[0.10] bg-slate-950/45 px-6 pr-28 text-sm text-white/90 placeholder:text-slate-400/90 shadow-[inset_0_1px_0_rgba(255,255,255,0.035)] backdrop-blur-xl transition-all duration-300 focus:border-sky-200/25 focus:outline-none focus:ring-2 focus:ring-sky-300/[0.08]"
            />
            <div className="absolute right-3 top-1/2 flex -translate-y-1/2 items-center gap-2">
              <button
                type="button"
                className="flex h-11 w-11 items-center justify-center rounded-2xl border border-white/[0.04] text-slate-400 transition-all hover:bg-white/[0.05] hover:text-white/80"
              >
                <Mic className="w-4 h-4" />
              </button>
              <button
                type="submit"
                disabled={!searchQuery.trim()}
                className="flex h-11 w-11 items-center justify-center rounded-2xl border border-sky-100/[0.08] bg-slate-800/80 text-slate-300 shadow-[inset_0_1px_0_rgba(255,255,255,0.05)] transition-all hover:bg-slate-700/80 disabled:cursor-not-allowed disabled:opacity-30"
              >
                <Send className="w-4 h-4" />
              </button>
            </div>
          </div>
          <div className="mt-2 text-center text-[11px] text-slate-400/80">
            Enter to send · Shift+Enter for new line
          </div>
        </motion.form>
      </div>

      {/* Left sidebar icons */}
      <div className="absolute left-3 top-[82px] bottom-5 z-20 flex w-[62px] flex-col items-center justify-center gap-4 rounded-[22px] border border-white/[0.055] bg-slate-950/15 py-5 backdrop-blur-md">
        <button className="w-10 h-10 rounded-xl bg-cyan-400/20 border border-cyan-400/30 flex items-center justify-center text-cyan-400 hover:bg-cyan-400/30 transition-colors">
          <Search className="w-5 h-5" />
        </button>
        <button 
          onClick={() => handleSelect(MODES.COMPANY)}
          className="w-10 h-10 rounded-xl bg-white/5 border border-white/10 flex items-center justify-center text-white/60 hover:bg-white/10 hover:text-white/80 transition-colors"
        >
          <Database className="w-5 h-5" />
        </button>
        <button 
          onClick={() => handleSelect(MODES.UPLOAD)}
          className="w-10 h-10 rounded-xl bg-white/5 border border-white/10 flex items-center justify-center text-white/60 hover:bg-white/10 hover:text-white/80 transition-colors"
        >
          <Upload className="w-5 h-5" />
        </button>
      </div>

      {/* Right sidebar icons */}
      <div className="absolute right-3 top-[82px] bottom-5 z-20 flex w-[62px] flex-col items-center justify-center gap-4 rounded-[22px] border border-white/[0.055] bg-slate-950/15 py-5 backdrop-blur-md">
        <button 
          onClick={() => navigate('/admin')}
          className="w-10 h-10 rounded-xl bg-white/5 border border-white/10 flex items-center justify-center text-white/60 hover:bg-white/10 hover:text-white/80 transition-colors"
        >
          <Shield className="w-5 h-5" />
        </button>
        <button className="w-10 h-10 rounded-xl bg-white/5 border border-white/10 flex items-center justify-center text-white/60 hover:bg-white/10 hover:text-white/80 transition-colors">
          <Building2 className="w-5 h-5" />
        </button>
        <button 
          onClick={handleLogout}
          className="w-10 h-10 rounded-xl bg-white/5 border border-white/10 flex items-center justify-center text-white/60 hover:bg-white/10 hover:text-white/80 transition-colors"
        >
          <LogOut className="w-5 h-5" />
        </button>
      </div>
    </div>
  );
};

export default Landing;
