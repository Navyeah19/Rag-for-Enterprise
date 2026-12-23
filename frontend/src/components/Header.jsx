import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { motion } from 'framer-motion';
import {
  Wifi,
  WifiOff,
  ArrowLeft,
  Building2,
  Upload,
  LogOut,
  ShieldCheck,
  Moon,
  Sun,
  Settings,
  GitCompareArrows,
  Info,
  Menu,
} from 'lucide-react';
import toast from 'react-hot-toast';
import { checkHealth } from '../services/api';
import { MODES } from '../context/AppContext';
import { useAuth } from '../context/AuthContext';

const Header = ({ workspace, onBack, onOpenMobileSidebar }) => {
  const navigate = useNavigate();
  const { user, logout, theme, toggleTheme } = useAuth();
  const [isOnline, setIsOnline] = useState(true);

  useEffect(() => {
    const ping = async () => {
      try {
        await checkHealth();
        setIsOnline(true);
      } catch {
        setIsOnline(false);
      }
    };
    ping();
    const interval = setInterval(ping, 30000);
    return () => clearInterval(interval);
  }, []);

  const config =
    workspace === MODES.UPLOAD
      ? { label: 'Document Workspace', icon: Upload }
      : workspace === MODES.COMPANY
        ? { label: 'Knowledge Workspace', icon: Building2 }
        : { label: workspace || 'Knowledge Workspace', icon: Building2 };

  const ModeIcon = config.icon;

  const handleLogout = async () => {
    await logout();
    toast.success('Signed out');
    navigate('/login');
  };

  return (
    <motion.header
      initial={{ y: -10, opacity: 0 }}
      animate={{ y: 0, opacity: 1 }}
      transition={{ duration: 0.3 }}
      className="querya-topbar flex items-center justify-between px-4 sm:px-6 py-3 glass-card rounded-none border-x-0 border-t-0"
    >
      <div className="flex items-center gap-2.5 sm:gap-3 min-w-0">
        {onOpenMobileSidebar && (
          <button
            type="button"
            onClick={onOpenMobileSidebar}
            aria-label="Open conversations menu"
            title="Open conversations menu"
            className="p-2 rounded-lg text-secondary-text hover:text-white hover:bg-white/5 transition-all md:hidden"
          >
            <Menu className="w-4 h-4" />
          </button>
        )}
        <button
          onClick={onBack}
          aria-label="Back to workspaces"
          className="p-1.5 rounded-lg text-muted hover:text-white hover:bg-white/5 transition-all md:hidden"
        >
          <ArrowLeft className="w-4 h-4" />
        </button>
        <div className="flex items-center gap-2.5 min-w-0">
          <ModeIcon className="w-4 h-4 text-primary shrink-0" />
          <span className="text-[0.9375rem] font-medium text-secondary-text truncate">{config.label}</span>
        </div>
        <div className="h-2 w-2 rounded-full bg-success animate-pulse hidden sm:block" />
      </div>

      <div className="flex items-center gap-2.5 sm:gap-3">
        <div className="status-pill hidden sm:inline-flex">
          {isOnline ? (
            <>
              <Wifi className="w-3.5 h-3.5 text-success" />
              <span className="text-success">Connected</span>
            </>
          ) : (
            <>
              <WifiOff className="w-3.5 h-3.5 text-error" />
              <span className="text-error">Disconnected</span>
            </>
          )}
        </div>

        <button
          onClick={() => navigate('/about')}
          className="ghost-btn flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-sm font-medium"
          title="About Querya"
        >
          <Info className="w-4 h-4 text-glow" />
          <span className="hidden sm:inline">About</span>
        </button>

        <button
          onClick={() => navigate('/change-impact')}
          className="ghost-btn flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-sm font-medium"
          title="Change Impact Analyzer"
        >
          <GitCompareArrows className="w-4 h-4 text-primary" />
          <span className="hidden sm:inline">Impact</span>
        </button>

        {user?.role === 'admin' && (
          <button
            onClick={() => navigate('/admin')}
            className="ghost-btn flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-sm font-medium"
            title="Admin dashboard"
          >
            <ShieldCheck className="w-4 h-4 text-glow" />
            <span className="hidden sm:inline">Admin</span>
          </button>
        )}

        <button
          onClick={toggleTheme}
          className="ghost-btn p-2.5 rounded-lg"
          title={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}
        >
          {theme === 'dark' ? <Sun className="w-4 h-4" /> : <Moon className="w-4 h-4" />}
        </button>

        {user && (
          <div className="glass-raised flex items-center gap-2.5 px-3.5 py-1.5 rounded-lg">
            <div className="querya-brand-gradient flex items-center justify-center w-7 h-7 rounded-full">
              <span className="text-[0.8125rem] font-bold text-white">
                {(user.name || user.email || '?').charAt(0).toUpperCase()}
              </span>
            </div>
            <div className="hidden sm:block leading-tight">
              <p className="text-sm font-medium text-white">{user.name || user.email}</p>
              <p className="text-[0.8125rem] text-muted capitalize">{user.role}</p>
            </div>
          </div>
        )}

        <button
          onClick={handleLogout}
          className="ghost-btn p-2.5 rounded-lg hover:!text-error hover:!border-error/40"
          title="Sign out"
        >
          <LogOut className="w-4 h-4" />
        </button>
      </div>
    </motion.header>
  );
};

export default Header;
