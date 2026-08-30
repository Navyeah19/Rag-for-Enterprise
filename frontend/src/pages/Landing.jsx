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
} from 'lucide-react';
import toast from 'react-hot-toast';
import { useApp, MODES } from '../context/AppContext';
import { useAuth } from '../context/AuthContext';
import { listWorkspaces } from '../services/api';

const ModeCard = ({ title, description, icon: Icon, badges, gradient, delay, onClick }) => (
  <motion.button
    initial={{ opacity: 0, y: 30 }}
    animate={{ opacity: 1, y: 0 }}
    transition={{ duration: 0.5, delay }}
    whileHover={{ scale: 1.02, y: -4 }}
    whileTap={{ scale: 0.98 }}
    onClick={onClick}
    className="group relative w-full max-w-md text-left p-8 glass-card hover:border-primary/40 transition-all duration-300 cursor-pointer overflow-hidden"
  >
    <div
      className={`absolute inset-0 opacity-0 group-hover:opacity-100 transition-opacity duration-500 bg-gradient-to-br ${gradient}`}
      style={{ opacity: 0.05 }}
    />
    <div className="absolute inset-0 opacity-0 group-hover:opacity-100 transition-opacity duration-500 bg-gradient-to-br from-primary/10 to-secondary/5" />

    <div className="relative z-10">
      <div className="w-14 h-14 rounded-2xl bg-gradient-to-br from-primary to-secondary flex items-center justify-center mb-6 group-hover:shadow-glow transition-shadow">
        <Icon className="w-7 h-7 text-white" />
      </div>

      <h2 className="text-2xl font-semibold text-white mb-3">{title}</h2>
      <p className="text-sm text-secondary-text leading-relaxed mb-6">{description}</p>

      <div className="flex flex-wrap gap-2">
        {badges.map(({ label, icon: BadgeIcon }) => (
          <span
            key={label}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-full text-xs font-medium bg-white/[0.06] border border-border text-muted"
          >
            <BadgeIcon className="w-3 h-3 text-primary" />
            {label}
          </span>
        ))}
      </div>
    </div>
  </motion.button>
);

const Landing = () => {
  const navigate = useNavigate();
  const { selectWorkspace } = useApp();
  const { user, logout } = useAuth();
  const [extraWorkspaces, setExtraWorkspaces] = useState([]);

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

  return (
    <div className="min-h-full flex flex-col items-center justify-center px-6 py-12 relative overflow-hidden">
      <div className="absolute top-1/4 left-1/4 w-96 h-96 bg-primary/10 rounded-full blur-[120px] pointer-events-none" />
      <div className="absolute bottom-1/4 right-1/4 w-80 h-80 bg-secondary/10 rounded-full blur-[100px] pointer-events-none" />

      <div className="absolute top-0 inset-x-0 flex items-center justify-between px-6 py-4 z-20">
        {user ? (
          <div className="flex items-center gap-2">
            <div className="w-8 h-8 rounded-full bg-gradient-to-br from-primary to-secondary flex items-center justify-center">
              <span className="text-xs font-bold text-white">
                {(user.name || user.email || '?').charAt(0).toUpperCase()}
              </span>
            </div>
            <div className="leading-tight">
              <p className="text-xs text-white">{user.name || user.email}</p>
              <p className="text-[10px] text-muted capitalize">{user.role}</p>
            </div>
          </div>
        ) : (
          <div />
        )}
        <div className="flex items-center gap-2">
          {user?.role === 'admin' && (
            <button
              onClick={() => navigate('/admin')}
              className="flex items-center gap-1.5 px-3 py-2 rounded-xl text-xs text-secondary-text bg-white/[0.06] border border-border hover:border-primary/40 transition-colors"
            >
              <ShieldCheck className="w-3.5 h-3.5 text-glow" />
              Admin
            </button>
          )}
          <button
            onClick={handleLogout}
            className="flex items-center gap-1.5 px-3 py-2 rounded-xl text-xs text-muted bg-white/[0.06] border border-border hover:text-error hover:border-error/40 transition-colors"
          >
            <LogOut className="w-3.5 h-3.5" />
            Sign out
          </button>
        </div>
      </div>

      <motion.div
        initial={{ opacity: 0, y: -20 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.6 }}
        className="text-center mb-12 relative z-10"
      >
        <div className="inline-flex items-center gap-2 px-4 py-1.5 rounded-full glass-card text-xs text-muted mb-6">
          <div className="w-1.5 h-1.5 rounded-full bg-success animate-pulse" />
          Enterprise RAG Platform
        </div>
        <h1 className="text-4xl md:text-5xl font-bold text-white mb-4 tracking-tight">
          How would you like to{' '}
          <span className="bg-gradient-to-r from-primary to-secondary bg-clip-text text-transparent">
            chat?
          </span>
        </h1>
        <p className="text-secondary-text max-w-lg mx-auto">
          Choose a workspace to get started. Search enterprise documents or upload your own files
          for private, persistent Q&amp;A.
        </p>
      </motion.div>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-6 max-w-4xl w-full relative z-10">
        <ModeCard
          title="Enterprise Workspace"
          description="Persistent chats over the enterprise knowledge base with citations and long-term memory."
          icon={Building2}
          badges={[
            { label: 'Secure', icon: Shield },
            { label: 'Preloaded', icon: Database },
          ]}
          gradient="from-primary/20 to-secondary/10"
          delay={0.1}
          onClick={() => handleSelect(MODES.COMPANY)}
        />
        <ModeCard
          title="Upload Workspace"
          description="Upload your own files per conversation and ask unlimited follow-up questions about them."
          icon={Upload}
          badges={[
            { label: 'Private', icon: Lock },
            { label: 'Persistent', icon: Clock },
          ]}
          gradient="from-secondary/20 to-primary/10"
          delay={0.2}
          onClick={() => handleSelect(MODES.UPLOAD)}
        />
        {extraWorkspaces.map((workspace, index) => (
          <ModeCard
            key={workspace.name}
            title={workspace.display_name || workspace.name}
            description={
              workspace.description || `Workspace ${workspace.name} · ${workspace.is_isolated ? 'isolated' : 'shared'}`
            }
            icon={Boxes}
            badges={[
              { label: workspace.is_isolated ? 'Isolated' : 'Shared', icon: Lock },
              { label: 'Member', icon: Database },
            ]}
            gradient="from-primary/20 to-secondary/10"
            delay={0.25 + index * 0.08}
            onClick={() => handleSelect(workspace.name)}
          />
        ))}
      </div>
    </div>
  );
};

export default Landing;
