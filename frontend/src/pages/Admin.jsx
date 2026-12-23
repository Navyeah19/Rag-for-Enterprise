import { useState, useEffect, useCallback, useMemo, useLayoutEffect, useRef, Fragment } from 'react';
import { useNavigate } from 'react-router-dom';
import { motion } from 'framer-motion';
import toast from 'react-hot-toast';
import {
  LayoutDashboard,
  Users,
  Boxes,
  Plug,
  Bot,
  Mail,
  Trash2,
  Plus,
  Play,
  RefreshCw,
  KeyRound,
  UserPlus,
  ShieldAlert,
  Clock,
  Save,
  BarChart3,
  CheckCircle,
  XCircle,
  AlertCircle,
  Eye,
  Search,
  Filter,
  ChevronLeft,
  ChevronRight,
  ChevronDown,
  ChevronUp,
  Layers,
  HelpCircle,
  Activity,
  FileText,
  Cpu,
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import { MODES } from '../context/AppContext';
import CountUp from '../components/CountUp';
import EvaluationTab from '../components/EvaluationTab';
import EmailTab from '../components/EmailTab';
import GoogleDriveConnector from '../components/GoogleDriveConnector';
import ModelUsageTab from '../components/ModelUsageTab';
import {
  adminStats,
  adminEvaluationSummary,
  adminEvaluationMetrics,
  adminEvaluationResults,
  adminStartBenchmark,
  adminBenchmarkStatus,
  adminBenchmarkRuns,
  adminBenchmarkResult,
  adminBenchmarkRunRecords,
  listUsers,
  createUser,
  updateUser,
  deleteUser,
  resetUserPassword,
  listWorkspaces,
  createWorkspace,
  updateWorkspace,
  deleteWorkspace,
  listWorkspaceMembers,
  addWorkspaceMember,
  removeWorkspaceMember,
  listConnectors,
  deleteConnector,
  runConnector,
  purgeExpiredSessions,
} from '../services/api';

const ROLES = ['admin', 'manager', 'employee', 'viewer'];
const ADMIN_TABS = ['overview', 'users', 'workspaces', 'connectors', 'email', 'evaluation', 'models'];

const initialAdminTab = () => {
  if (typeof window === 'undefined') return 'overview';
  const requested = new URLSearchParams(window.location.search).get('tab');
  return ADMIN_TABS.includes(requested) ? requested : 'overview';
};

const EVAL_TARGET_MIN = 0.90;
const EVAL_TARGET_PREFERRED = 0.95;
const LATENCY_TARGET_MS = 10000;

const ADMIN_TAB_ITEMS = [
  { key: 'overview', label: 'Overview', icon: LayoutDashboard },
  { key: 'users', label: 'Users', icon: Users },
  { key: 'workspaces', label: 'Workspaces', icon: Boxes },
  { key: 'connectors', label: 'Connectors', icon: Plug },
  { key: 'email', label: 'Email Assistant', icon: Mail },
  { key: 'evaluation', label: 'Evaluation', icon: BarChart3 },
  { key: 'models', label: 'Models & Usage', icon: Cpu },
];

const Tabs = ({ active, onChange }) => {
  const railRef = useRef(null);
  const tabRefs = useRef({});
  const activeRef = useRef(active);
  activeRef.current = active;

  const [hoveredKey, setHoveredKey] = useState(null);
  const [indicator, setIndicator] = useState({ left: 0, width: 0 });
  const [transitionsEnabled, setTransitionsEnabled] = useState(false);

  const visualActive = hoveredKey ?? active;

  useLayoutEffect(() => {
    const rail = railRef.current;
    const button = tabRefs.current[visualActive];
    if (!rail || !button) return undefined;

    const measure = () => {
      const nextLeft = button.offsetLeft;
      const nextWidth = button.offsetWidth;
      setIndicator((prev) => (
        prev.left === nextLeft && prev.width === nextWidth
          ? prev
          : { left: nextLeft, width: nextWidth }
      ));
    };

    measure();

    let cancelled = false;
    let rafId = null;
    if (!transitionsEnabled && button.offsetWidth > 0) {
      rafId = window.requestAnimationFrame(() => {
        if (!cancelled) setTransitionsEnabled(true);
      });
    }

    if (document.fonts?.ready) {
      document.fonts.ready.then(() => {
        if (!cancelled) measure();
      });
    }

    let observer;
    if (typeof ResizeObserver === 'undefined') {
      window.addEventListener('resize', measure);
    } else {
      observer = new ResizeObserver(measure);
      observer.observe(rail);
    }

    return () => {
      cancelled = true;
      if (rafId !== null) window.cancelAnimationFrame(rafId);
      if (observer) {
        observer.disconnect();
      } else {
        window.removeEventListener('resize', measure);
      }
    };
  }, [visualActive, transitionsEnabled]);

  const handleMouseEnter = (key) => {
    setHoveredKey(key);
    if (activeRef.current === key) {
      return;
    }
    activeRef.current = key;
    onChange(key);
  };

  const handleRailMouseLeave = () => {
    setHoveredKey(null);
  };

  const handleClick = (key) => {
    setHoveredKey(null);
    if (activeRef.current !== key) {
      activeRef.current = key;
      onChange(key);
    }
  };

  const handleFocus = (event, key) => {
    if (!event.currentTarget.matches?.(':focus-visible')) return;
    setHoveredKey(null);
    if (activeRef.current !== key) {
      activeRef.current = key;
      onChange(key);
    }
  };

  return (
    <nav
      className="admin-tab-rail mb-6"
      aria-label="Admin sections"
      ref={railRef}
      onMouseLeave={handleRailMouseLeave}
    >
      <span
        className="admin-tab-indicator"
        aria-hidden="true"
        style={{
          width: `${indicator.width}px`,
          transform: `translate3d(${indicator.left}px, 0, 0)`,
          opacity: indicator.width > 0 ? 1 : 0,
          transition: transitionsEnabled ? undefined : 'none',
        }}
      />
      {ADMIN_TAB_ITEMS.map(({ key, label }) => (
        <button
          key={key}
          ref={(element) => { tabRefs.current[key] = element; }}
          type="button"
          onClick={() => handleClick(key)}
          onMouseEnter={() => handleMouseEnter(key)}
          onFocus={(event) => handleFocus(event, key)}
          aria-current={active === key ? 'page' : undefined}
          className={`admin-tab-pill ${visualActive === key ? 'is-active' : ''}`}
        >
          <motion.span className="admin-tab-label" whileTap={{ scale: 1.025 }} transition={{ duration: 0.16, ease: 'easeOut' }}>{label}</motion.span>
        </button>
      ))}
    </nav>
  );
};

const StatCard = ({ icon: Icon, label, value, accent }) => (
  <div className="admin-overview-stat group border-b border-white/[0.09] px-4 py-6 transition-colors hover:bg-white/[0.025]">
    <div className="flex min-w-0 items-center gap-3">
      <Icon className={`h-5 w-5 shrink-0 ${accent || 'text-muted'}`} />
      <p className="truncate text-[0.9375rem] font-medium text-secondary-text">{label}</p>
    </div>
    <p className="mt-4 text-4xl font-semibold leading-none tabular-nums tracking-tight text-white">
      <CountUp value={value ?? '—'} />
    </p>
  </div>
);

const OverviewTab = ({ stats, onPurge }) => (
  <div className="space-y-10">
    <section aria-labelledby="admin-overview-heading">
      <div className="mb-4 flex flex-wrap items-end justify-between gap-4">
        <div>
          <p className="mb-2 text-[0.8125rem] font-semibold uppercase tracking-[0.12em] text-muted">Platform snapshot</p>
          <h2 id="admin-overview-heading" className="text-[1.375rem] sm:text-2xl font-semibold tracking-tight text-white">Overview</h2>
        </div>
        <span className="text-sm text-muted">Workspace activity at a glance</span>
      </div>
      <div className="grid grid-cols-1 gap-x-8 sm:grid-cols-2 xl:grid-cols-4">
      <StatCard icon={Users} label="Users" value={stats?.users} accent="text-success" />
      <StatCard icon={Boxes} label="Workspaces" value={stats?.workspaces} accent="text-glow" />
      <StatCard icon={LayoutDashboard} label="Conversations" value={stats?.conversations} />
      <StatCard icon={Bot} label="Messages" value={stats?.messages} accent="text-primary" />
      <StatCard icon={Mail} label="Email Log" value={stats?.email_log_entries} accent="text-glow" />
      <StatCard icon={Plug} label="Connectors" value={stats?.connectors} />
      <StatCard icon={LayoutDashboard} label="KB Documents" value={stats?.kb_documents} />
      <StatCard icon={Clock} label="Memory Entries" value={stats?.memory_entries} />
      </div>
    </section>
    <section className="flex flex-wrap items-center justify-between gap-4 border-t border-white/[0.10] pt-8" aria-labelledby="session-housekeeping-heading">
      <div>
        <h3 id="session-housekeeping-heading" className="text-[1.125rem] font-medium text-white">Session housekeeping</h3>
        <p className="mt-1.5 text-[0.9375rem] text-muted">Remove refresh-token sessions that have expired.</p>
      </div>
      <button
        onClick={onPurge}
        className="flex items-center gap-2 px-4 py-2.5 rounded-xl text-sm font-medium text-error bg-error/10 border border-error/30 hover:bg-error/20 transition-colors"
      >
        <Trash2 className="w-4 h-4" />
        Purge expired sessions
      </button>
    </section>
  </div>
);

const UsersTab = ({ onChanged }) => {
  const { user } = useAuth();
  const [users, setUsers] = useState([]);
  const [loading, setLoading] = useState(true);
  const [form, setForm] = useState({ email: '', name: '', password: '', role: 'employee' });
  const [resetFor, setResetFor] = useState(null);
  const [resetPassword, setResetPassword] = useState('');

  const fetchUsers = useCallback(async () => {
    setLoading(true);
    try {
      setUsers(await listUsers());
    } catch (error) {
      toast.error(`Failed to load users: ${error.message}`);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchUsers();
  }, [fetchUsers]);

  const handleCreate = async (e) => {
    e.preventDefault();
    try {
      await createUser(form);
      toast.success('User created');
      setForm({ email: '', name: '', password: '', role: 'employee' });
      await fetchUsers();
      onChanged?.();
    } catch (error) {
      toast.error(error.message);
    }
  };

  const handleToggleActive = async (target) => {
    if (target.id === user?.id) {
      toast.error('You cannot deactivate your own account');
      return;
    }
    try {
      await updateUser(target.id, { is_active: !target.is_active });
      await fetchUsers();
    } catch (error) {
      toast.error(error.message);
    }
  };

  const handleDelete = async (target) => {
    if (target.id === user?.id) {
      toast.error('You cannot delete your own account');
      return;
    }
    if (!window.confirm(`Delete user ${target.email}?`)) return;
    try {
      await deleteUser(target.id);
      toast.success('User deleted');
      await fetchUsers();
    } catch (error) {
      toast.error(error.message);
    }
  };

  const handleReset = async (target) => {
    if (!resetPassword || resetPassword.length < 8) {
      toast.error('New password must be at least 8 characters');
      return;
    }
    try {
      await resetUserPassword(target.id, resetPassword);
      toast.success('Password reset');
      setResetFor(null);
      setResetPassword('');
    } catch (error) {
      toast.error(error.message);
    }
  };

  return (
    <div className="space-y-7">
      <form
        onSubmit={handleCreate}
        className="p-6 rounded-2xl bg-white/[0.04] border border-border space-y-4"
      >
        <p className="text-[0.8125rem] font-semibold uppercase tracking-[0.1em] text-muted flex items-center gap-2">
          <UserPlus className="w-4 h-4 text-primary" /> Create user
        </p>
        <div className="grid grid-cols-1 md:grid-cols-4 gap-3.5">
          <input
            type="email"
            required
            placeholder="email@company.com"
            value={form.email}
            onChange={(e) => setForm({ ...form, email: e.target.value })}
            className="glass-input rounded-xl px-4 py-3 text-[0.9375rem] text-white placeholder:text-muted focus:outline-none focus:border-primary/50"
          />
          <input
            type="text"
            placeholder="Full name"
            value={form.name}
            onChange={(e) => setForm({ ...form, name: e.target.value })}
            className="glass-input rounded-xl px-4 py-3 text-[0.9375rem] text-white placeholder:text-muted focus:outline-none focus:border-primary/50"
          />
          <input
            type="password"
            required
            minLength={8}
            placeholder="Temporary password (min 8)"
            value={form.password}
            onChange={(e) => setForm({ ...form, password: e.target.value })}
            className="glass-input rounded-xl px-4 py-3 text-[0.9375rem] text-white placeholder:text-muted focus:outline-none focus:border-primary/50"
          />
          <select
            value={form.role}
            onChange={(e) => setForm({ ...form, role: e.target.value })}
            className="glass-input rounded-xl px-4 py-3 text-[0.9375rem] text-white focus:outline-none focus:border-primary/50"
          >
            {ROLES.map((role) => (
              <option key={role} value={role} className="bg-background">
                {role}
              </option>
            ))}
          </select>
        </div>
        <button
          type="submit"
          className="flex items-center gap-2 px-5 py-2.5 rounded-xl text-[0.9375rem] font-medium gradient-btn text-white"
        >
          <Plus className="w-4 h-4" /> Create user
        </button>
      </form>

      <div className="rounded-2xl bg-white/[0.04] border border-border overflow-hidden">
        <div className="px-6 py-4 border-b border-border flex items-center justify-between">
          <p className="text-[1.0625rem] font-medium text-white">Users ({users.length})</p>
        </div>
        {loading ? (
          <p className="text-[0.9375rem] text-muted text-center py-10">Loading users...</p>
        ) : (
          <div className="divide-y divide-border">
            {users.map((target) => (
              <div key={target.id} className="flex flex-wrap items-center gap-3.5 px-6 py-4">
                <div className="flex-1 min-w-0">
                  <p className="text-[0.9375rem] text-white truncate">
                    {target.name || '—'} <span className="text-muted">· {target.email}</span>
                  </p>
                  <div className="flex flex-wrap items-center gap-2 mt-1.5">
                    <span className="text-[0.8125rem] px-2.5 py-0.5 rounded-full bg-primary/15 text-glow capitalize">
                      {target.role}
                    </span>
                    <span
                      className={`text-[0.8125rem] px-2.5 py-0.5 rounded-full capitalize ${
                        target.is_active ? 'bg-success/15 text-success' : 'bg-error/15 text-error'
                      }`}
                    >
                      {target.is_active ? 'active' : 'disabled'}
                    </span>
                    {target.id === user?.id && (
                      <span className="text-[0.8125rem] text-muted">you</span>
                    )}
                  </div>
                </div>
                <button
                  onClick={() => setResetFor(resetFor === target.id ? null : target.id)}
                  className="flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-sm text-secondary-text bg-white/[0.04] border border-border hover:border-primary/40"
                  title="Reset password"
                >
                  <KeyRound className="w-3.5 h-3.5" />
                  Reset
                </button>
                <button
                  onClick={() => handleToggleActive(target)}
                  className="px-3.5 py-2 rounded-lg text-sm text-secondary-text bg-white/[0.04] border border-border hover:border-glow/40"
                  title={target.is_active ? 'Disable' : 'Enable'}
                >
                  {target.is_active ? 'Disable' : 'Enable'}
                </button>
                <button
                  onClick={() => handleDelete(target)}
                  className="p-2 rounded-lg text-muted bg-white/[0.04] border border-border hover:text-error hover:border-error/40"
                  title="Delete user"
                >
                  <Trash2 className="w-4 h-4" />
                </button>
              </div>
            ))}
          </div>
        )}
      </div>

      {resetFor && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-6">
          <div className="glass-card p-7 w-full max-w-md space-y-5 rounded-2xl">
            <p className="text-[1.1875rem] font-semibold text-white">Reset password</p>
            <input
              type="password"
              autoFocus
              minLength={8}
              placeholder="New password (min 8)"
              value={resetPassword}
              onChange={(e) => setResetPassword(e.target.value)}
              className="w-full glass-input rounded-xl px-4 py-3 text-[0.9375rem] text-white placeholder:text-muted focus:outline-none focus:border-primary/50"
            />
            <div className="flex gap-3">
              <button
                onClick={() => handleReset({ id: resetFor })}
                className="flex-1 flex items-center justify-center gap-2 px-5 py-2.5 rounded-xl text-[0.9375rem] font-medium gradient-btn text-white"
              >
                <Save className="w-4 h-4" /> Save
              </button>
              <button
                onClick={() => {
                  setResetFor(null);
                  setResetPassword('');
                }}
                className="px-5 py-2.5 rounded-xl text-[0.9375rem] text-muted bg-white/[0.04] border border-border"
              >
                Cancel
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

const WorkspacesTab = ({ onChanged }) => {
  const [workspaces, setWorkspaces] = useState([]);
  const [form, setForm] = useState({ name: '', display_name: '', description: '', is_isolated: true });
  const [members, setMembers] = useState({});
  const [users, setUsers] = useState([]);

  const fetchAll = useCallback(async () => {
    try {
      const [ws, us] = await Promise.all([listWorkspaces(), listUsers()]);
      setWorkspaces(ws);
      setUsers(us);
    } catch (error) {
      toast.error(error.message);
    }
  }, []);

  useEffect(() => {
    fetchAll();
  }, [fetchAll]);

  const loadMembers = async (name) => {
    try {
      const list = await listWorkspaceMembers(name);
      setMembers((prev) => ({ ...prev, [name]: list }));
    } catch (error) {
      toast.error(error.message);
    }
  };

  const handleCreate = async (e) => {
    e.preventDefault();
    try {
      await createWorkspace(form);
      toast.success('Workspace created');
      setForm({ name: '', display_name: '', description: '', is_isolated: true });
      await fetchAll();
      onChanged?.();
    } catch (error) {
      toast.error(error.message);
    }
  };

  const handleDelete = async (name) => {
    if (!window.confirm(`Delete workspace "${name}"?`)) return;
    try {
      await deleteWorkspace(name);
      toast.success('Workspace deleted');
      await fetchAll();
    } catch (error) {
      toast.error(error.message);
    }
  };

  const handleAddMember = async (name, userId, role) => {
    if (!userId) return;
    try {
      await addWorkspaceMember(name, userId, role);
      await loadMembers(name);
    } catch (error) {
      toast.error(error.message);
    }
  };

  const handleRemoveMember = async (name, userId) => {
    try {
      await removeWorkspaceMember(name, userId);
      await loadMembers(name);
    } catch (error) {
      toast.error(error.message);
    }
  };

  const handleToggleIsolated = async (workspace) => {
    try {
      const updated = await updateWorkspace(workspace.name, { is_isolated: !workspace.is_isolated });
      toast.success(`Workspace isolation ${updated.is_isolated ? 'enabled' : 'disabled'}`);
      await fetchAll();
    } catch (error) {
      toast.error(error.message);
    }
  };

  return (
    <div className="space-y-7">
      <form onSubmit={handleCreate} className="p-6 rounded-2xl bg-white/[0.04] border border-border space-y-4">
        <p className="text-[0.8125rem] font-semibold uppercase tracking-[0.1em] text-muted">Create workspace</p>
        <div className="grid grid-cols-1 md:grid-cols-4 gap-3.5">
          <input
            required
            placeholder="workspace-key"
            value={form.name}
            onChange={(e) => setForm({ ...form, name: e.target.value })}
            className="glass-input rounded-xl px-4 py-3 text-[0.9375rem] text-white placeholder:text-muted focus:outline-none focus:border-primary/50"
          />
          <input
            placeholder="Display name"
            value={form.display_name}
            onChange={(e) => setForm({ ...form, display_name: e.target.value })}
            className="glass-input rounded-xl px-4 py-3 text-[0.9375rem] text-white placeholder:text-muted focus:outline-none focus:border-primary/50"
          />
          <input
            placeholder="Description"
            value={form.description}
            onChange={(e) => setForm({ ...form, description: e.target.value })}
            className="glass-input rounded-xl px-4 py-3 text-[0.9375rem] text-white placeholder:text-muted focus:outline-none focus:border-primary/50"
          />
          <button
            type="submit"
            className="flex items-center justify-center gap-2 px-5 py-3 rounded-xl text-[0.9375rem] font-medium gradient-btn text-white"
          >
            <Plus className="w-4 h-4" /> Create
          </button>
        </div>
      </form>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
        {workspaces.map((workspace) => (
          <div key={workspace.name} className="rounded-2xl bg-white/[0.04] border border-border p-5 space-y-4">
            <div className="flex items-center justify-between gap-3">
              <div className="min-w-0">
                <p className="text-[1.0625rem] font-medium text-white truncate">{workspace.display_name || workspace.name}</p>
                <p className="text-sm text-muted mt-0.5">
                  {workspace.name} · {workspace.description || 'No description'}
                </p>
              </div>
              <div className="flex items-center gap-2 shrink-0">
                <span
                  className={`text-[0.8125rem] px-3 py-1 rounded-full ${
                    workspace.is_isolated ? 'bg-success/15 text-success' : 'bg-glow/15 text-glow'
                  }`}
                >
                  {workspace.is_isolated ? 'isolated' : 'shared'}
                </span>
                <button
                  onClick={() => handleToggleIsolated(workspace)}
                  className="p-2 rounded-lg text-muted bg-white/[0.04] border border-border hover:text-glow hover:border-glow/40"
                  title="Toggle isolation"
                >
                  <RefreshCw className="w-4 h-4" />
                </button>
                <button
                  onClick={() => handleDelete(workspace.name)}
                  disabled={workspace.name === 'enterprise' || workspace.name === 'upload'}
                  className="p-2 rounded-lg text-muted bg-white/[0.04] border border-border hover:text-error hover:border-error/40 disabled:opacity-30"
                  title="Delete workspace"
                >
                  <Trash2 className="w-4 h-4" />
                </button>
              </div>
            </div>

            <div className="flex items-center gap-2.5">
              <select
                className="flex-1 glass-input rounded-xl px-4 py-2.5 text-sm text-white focus:outline-none"
                defaultValue=""
                onChange={(e) => {
                  if (e.target.value) {
                    handleAddMember(workspace.name, e.target.value, 'viewer');
                    e.target.value = '';
                  }
                }}
              >
                <option value="" className="bg-background">Add member...</option>
                {users
                  .filter((u) => !(members[workspace.name] || []).some((m) => m.user_id === u.id))
                  .map((u) => (
                    <option key={u.id} value={u.id} className="bg-background">
                      {u.email} ({u.role})
                    </option>
                  ))}
              </select>
              <button
                onClick={() => loadMembers(workspace.name)}
                className="p-2.5 rounded-lg text-muted bg-white/[0.04] border border-border hover:text-primary"
                title="Refresh members"
              >
                <RefreshCw className="w-4 h-4" />
              </button>
            </div>

            {members[workspace.name]?.length > 0 && (
              <div className="flex flex-wrap gap-2">
                {members[workspace.name].map((m) => (
                  <span
                    key={m.user_id}
                    className="inline-flex items-center gap-2 px-3 py-1 rounded-lg text-[0.8125rem] bg-white/[0.04] border border-border text-secondary-text"
                  >
                    {m.email} <span className="text-primary capitalize">({m.role})</span>
                    <button
                      onClick={() => handleRemoveMember(workspace.name, m.user_id)}
                      className="text-muted hover:text-error"
                      title="Remove member"
                    >
                      <Trash2 className="w-3.5 h-3.5" />
                    </button>
                  </span>
                ))}
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
};

const ConnectorsTab = () => {
  const navigate = useNavigate();
  const [connectors, setConnectors] = useState([]);
  const [running, setRunning] = useState(null);
  // Hide disposable test fixtures from the day-to-day connector workspace.
  const visibleConnectors = connectors.filter((connector) => !/^test-/i.test(connector.name || ''));

  const fetchAll = useCallback(async () => {
    try {
      setConnectors(await listConnectors());
    } catch (error) {
      toast.error(error.message);
    }
  }, []);

  useEffect(() => {
    fetchAll();
  }, [fetchAll]);

  useEffect(() => {
    const hasRunning = connectors.some((c) => c.status === 'running');
    if (!hasRunning) return;
    const interval = setInterval(() => {
      fetchAll();
    }, 2000);
    return () => clearInterval(interval);
  }, [connectors, fetchAll]);

  const handleRun = async (connector) => {
    setRunning(connector.id);
    try {
      const result = await runConnector(connector.id);
      if (result.status === 'success') {
        toast.success(`Indexed ${result.files_indexed} files (${result.chunks_indexed} chunks)`);
      } else if (result.status === 'started') {
        toast.success(result.message || 'Connector ingestion started in background');
      } else if (result.status === 'already_running') {
        toast.info(result.message || 'Connector is already running');
      } else {
        toast.error(result.message || 'Connector run failed');
      }
    } catch (error) {
      toast.error(error.message);
    } finally {
      setRunning(null);
      await fetchAll();
    }
  };

  const handleDelete = async (connector) => {
    if (!window.confirm(`Delete connector "${connector.name}"?`)) return;
    try {
      await deleteConnector(connector.id);
      toast.success('Connector deleted');
      await fetchAll();
    } catch (error) {
      toast.error(error.message);
    }
  };

  const handleDriveImported = ({ conversationId }) => {
    navigate(`/chat/${MODES.UPLOAD}`, { state: { driveImportConversationId: conversationId } });
  };

  return (
    <div className="space-y-7">
      <GoogleDriveConnector onImported={handleDriveImported} />

      {visibleConnectors.length === 0 ? (
        <p className="text-[0.9375rem] text-muted text-center py-10">
          {connectors.length > 0
            ? 'No workspace connectors to show. Temporary test entries are hidden.'
            : 'No connectors yet. Connect Google Drive above to ingest documents.'}
        </p>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-5">
          {visibleConnectors.map((connector) => (
            <div key={connector.id} className="glass-card connector-card p-5 sm:p-6 space-y-3.5">
              <div className="flex items-center justify-between gap-3">
                <div className="flex items-center gap-2.5 min-w-0">
                  <Plug className="w-4 h-4 text-primary flex-shrink-0" />
                  <p className="text-[1.0625rem] font-medium text-white truncate">{connector.name}</p>
                </div>
                <div className="flex items-center gap-2 shrink-0">
                  <button
                    onClick={() => handleRun(connector)}
                    disabled={running === connector.id || connector.status === 'running'}
                    className="flex items-center gap-1.5 px-3.5 py-2 rounded-lg text-sm font-medium text-white bg-primary/20 border border-primary/30 hover:bg-primary/30 disabled:opacity-50"
                  >
                    {running === connector.id || connector.status === 'running' ? (
                      <RefreshCw className="w-3.5 h-3.5 animate-spin" />
                    ) : (
                      <Play className="w-3.5 h-3.5" />
                    )}
                    Run
                  </button>
                  <button
                    onClick={() => handleDelete(connector)}
                    className="p-2 rounded-lg text-muted bg-white/[0.04] border border-border hover:text-error hover:border-error/40"
                    title="Delete connector"
                  >
                    <Trash2 className="w-4 h-4" />
                  </button>
                </div>
              </div>
              <p className="text-sm text-muted">
                {connector.type} · workspace: {connector.workspace}
              </p>
              <div className="flex flex-wrap items-center gap-2.5 text-[0.8125rem]">
                <span
                  className={`px-2.5 py-1 rounded-full capitalize ${
                    connector.status === 'success'
                      ? 'bg-success/15 text-success'
                      : connector.status === 'failed'
                        ? 'bg-error/15 text-error'
                        : 'bg-glow/15 text-glow'
                  }`}
                >
                  {connector.status === 'running' && connector.total_chunks > 0
                    ? `running (${connector.processed_chunks || 0}/${connector.total_chunks} chunks)`
                    : connector.status}
                </span>
                <span className="text-muted">{connector.file_count} files</span>
                <span className="text-muted">{connector.chunk_count} chunks</span>
                {connector.last_run_at && (
                  <span className="text-muted">{new Date(connector.last_run_at).toLocaleString()}</span>
                )}
              </div>
              {connector.error && <p className="text-sm text-error">{connector.error}</p>}
            </div>
          ))}
        </div>
      )}
    </div>
  );
};

const Admin = () => {
  const [activeTab, setActiveTab] = useState(initialAdminTab);
  const [stats, setStats] = useState(null);

  const refreshStats = useCallback(async () => {
    try {
      setStats(await adminStats());
    } catch (error) {
      toast.error(error.message);
    }
  }, []);

  useEffect(() => {
    refreshStats();
  }, [refreshStats]);

  const handlePurge = async () => {
    try {
      const result = await purgeExpiredSessions();
      toast.success(`Removed ${result.deleted} expired sessions`);
      await refreshStats();
    } catch (error) {
      toast.error(error.message);
    }
  };

  return (
    <div className="flex flex-col h-full">
      <div className="admin-page-header px-6 sm:px-8 lg:px-10 py-5 flex items-center justify-between gap-4">
        <div>
          <h1 className="text-[1.75rem] sm:text-[2rem] font-semibold tracking-tight text-white">Admin</h1>
          <p className="text-[0.9375rem] text-muted mt-0.5">Platform administration, governance and observability</p>
        </div>
        <button
          onClick={refreshStats}
          className="p-2.5 rounded-xl text-muted bg-white/[0.04] border border-border hover:text-white"
          title="Refresh"
        >
          <RefreshCw className="w-5 h-5" />
        </button>
      </div>

      <div className="flex-1 min-h-0 overflow-y-auto px-6 sm:px-8 lg:px-10 py-6" style={{ scrollbarGutter: 'stable' }}>
        <Tabs active={activeTab} onChange={setActiveTab} />
        {activeTab === 'overview' && <OverviewTab stats={stats} onPurge={handlePurge} />}
        {activeTab === 'users' && <UsersTab onChanged={refreshStats} />}
        {activeTab === 'workspaces' && <WorkspacesTab onChanged={refreshStats} />}
        {activeTab === 'connectors' && <ConnectorsTab />}
        {activeTab === 'email' && <EmailTab />}
        {activeTab === 'evaluation' && <EvaluationTab />}
        {activeTab === 'models' && <ModelUsageTab />}
      </div>
    </div>
  );
};

export default Admin;
