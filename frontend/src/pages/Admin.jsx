import { useState, useEffect, useCallback, useMemo, Fragment } from 'react';
import { motion } from 'framer-motion';
import toast from 'react-hot-toast';
import {
  LayoutDashboard,
  Users,
  Boxes,
  Plug,
  ScrollText,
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
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import CountUp from '../components/CountUp';
import {
  adminStats,
  adminAudit,
  adminAgentEvents,
  adminEmailLog,
  adminEvaluationSummary,
  adminEvaluationMetrics,
  adminEvaluationResults,
  adminStartBenchmark,
  adminBenchmarkStatus,
  adminBenchmarkRuns,
  adminBenchmarkResult,
  getEvaluationDataset,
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
  createConnector,
  deleteConnector,
  runConnector,
  purgeExpiredSessions,
} from '../services/api';

const ROLES = ['admin', 'manager', 'employee', 'viewer'];

const Tabs = ({ active, onChange }) => {
  const tabs = [
    { key: 'overview', label: 'Overview', icon: LayoutDashboard },
    { key: 'users', label: 'Users', icon: Users },
    { key: 'workspaces', label: 'Workspaces', icon: Boxes },
    { key: 'connectors', label: 'Connectors', icon: Plug },
    { key: 'audit', label: 'Audit', icon: ScrollText },
    { key: 'agent', label: 'Agent Events', icon: Bot },
    { key: 'email', label: 'Email Log', icon: Mail },
    { key: 'evaluation', label: 'Evaluation', icon: BarChart3 },
  ];
  return (
    <div className="flex flex-wrap gap-1.5 p-1.5 rounded-2xl bg-white/[0.04] border border-border mb-6 overflow-x-auto">
      {tabs.map(({ key, label, icon: Icon }) => (
        <button
          key={key}
          onClick={() => onChange(key)}
          className={`flex items-center gap-2 px-3.5 py-2 rounded-xl text-xs font-medium transition-all whitespace-nowrap ${
            active === key
              ? 'bg-primary/20 text-white border border-primary/30'
              : 'text-muted hover:text-secondary-text border border-transparent'
          }`}
        >
          <Icon className="w-3.5 h-3.5" />
          {label}
        </button>
      ))}
    </div>
  );
};

const StatCard = ({ icon: Icon, label, value, accent }) => (
  <div className="p-4 rounded-2xl bg-white/[0.04] border border-border">
    <div className="flex items-center gap-2 mb-2">
      <Icon className={`w-4 h-4 ${accent || 'text-primary'}`} />
      <span className="text-[10px] uppercase tracking-widest text-muted">{label}</span>
    </div>
    <p className="text-2xl font-semibold text-white"><CountUp value={value ?? '—'} /></p>
  </div>
);

const OverviewTab = ({ stats, onPurge }) => (
  <div className="space-y-5">
    <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
      <StatCard icon={Users} label="Users" value={stats?.users} accent="text-success" />
      <StatCard icon={Boxes} label="Workspaces" value={stats?.workspaces} accent="text-glow" />
      <StatCard icon={LayoutDashboard} label="Conversations" value={stats?.conversations} />
      <StatCard icon={Bot} label="Messages" value={stats?.messages} accent="text-primary" />
      <StatCard icon={Plug} label="Connectors" value={stats?.connectors} accent="text-secondary" />
      <StatCard icon={Mail} label="Email Log" value={stats?.email_log_entries} accent="text-glow" />
      <StatCard icon={Bot} label="Agent Events" value={stats?.agent_events} accent="text-success" />
      <StatCard icon={ScrollText} label="Audit Events" value={stats?.audit_events} />
      <StatCard icon={LayoutDashboard} label="KB Documents" value={stats?.kb_documents} />
      <StatCard icon={Clock} label="Memory Entries" value={stats?.memory_entries} />
    </div>
    <div className="p-4 rounded-2xl bg-white/[0.04] border border-border flex flex-wrap items-center justify-between gap-3">
      <div>
        <p className="text-sm font-medium text-white">Session housekeeping</p>
        <p className="text-[11px] text-muted">Remove refresh-token sessions that have expired.</p>
      </div>
      <button
        onClick={onPurge}
        className="flex items-center gap-2 px-3.5 py-2 rounded-xl text-xs font-medium text-error bg-error/10 border border-error/30 hover:bg-error/20 transition-colors"
      >
        <Trash2 className="w-3.5 h-3.5" />
        Purge expired sessions
      </button>
    </div>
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
    <div className="space-y-6">
      <form
        onSubmit={handleCreate}
        className="p-4 rounded-2xl bg-white/[0.04] border border-border space-y-3"
      >
        <p className="text-[10px] uppercase tracking-widest text-muted flex items-center gap-1.5">
          <UserPlus className="w-3.5 h-3.5 text-primary" /> Create user
        </p>
        <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
          <input
            type="email"
            required
            placeholder="email@company.com"
            value={form.email}
            onChange={(e) => setForm({ ...form, email: e.target.value })}
            className="glass-input rounded-xl px-3 py-2 text-xs text-white placeholder:text-muted focus:outline-none focus:border-primary/50"
          />
          <input
            type="text"
            placeholder="Full name"
            value={form.name}
            onChange={(e) => setForm({ ...form, name: e.target.value })}
            className="glass-input rounded-xl px-3 py-2 text-xs text-white placeholder:text-muted focus:outline-none focus:border-primary/50"
          />
          <input
            type="password"
            required
            minLength={8}
            placeholder="Temporary password (min 8)"
            value={form.password}
            onChange={(e) => setForm({ ...form, password: e.target.value })}
            className="glass-input rounded-xl px-3 py-2 text-xs text-white placeholder:text-muted focus:outline-none focus:border-primary/50"
          />
          <select
            value={form.role}
            onChange={(e) => setForm({ ...form, role: e.target.value })}
            className="glass-input rounded-xl px-3 py-2 text-xs text-white focus:outline-none focus:border-primary/50"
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
          className="flex items-center gap-2 px-4 py-2 rounded-xl text-xs font-medium gradient-btn text-white"
        >
          <Plus className="w-3.5 h-3.5" /> Create user
        </button>
      </form>

      <div className="rounded-2xl bg-white/[0.04] border border-border overflow-hidden">
        <div className="px-4 py-3 border-b border-border flex items-center justify-between">
          <p className="text-xs font-medium text-white">Users ({users.length})</p>
        </div>
        {loading ? (
          <p className="text-xs text-muted text-center py-8">Loading users...</p>
        ) : (
          <div className="divide-y divide-border">
            {users.map((target) => (
              <div key={target.id} className="flex items-center gap-3 px-4 py-3">
                <div className="flex-1 min-w-0">
                  <p className="text-xs text-white truncate">
                    {target.name || '—'} <span className="text-muted">· {target.email}</span>
                  </p>
                  <div className="flex items-center gap-2 mt-1">
                    <span className="text-[10px] px-2 py-0.5 rounded-full bg-primary/15 text-glow capitalize">
                      {target.role}
                    </span>
                    <span
                      className={`text-[10px] px-2 py-0.5 rounded-full capitalize ${
                        target.is_active ? 'bg-success/15 text-success' : 'bg-error/15 text-error'
                      }`}
                    >
                      {target.is_active ? 'active' : 'disabled'}
                    </span>
                    {target.id === user?.id && (
                      <span className="text-[10px] text-muted">you</span>
                    )}
                  </div>
                </div>
                <button
                  onClick={() => setResetFor(resetFor === target.id ? null : target.id)}
                  className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-[10px] text-secondary-text bg-white/[0.04] border border-border hover:border-primary/40"
                  title="Reset password"
                >
                  <KeyRound className="w-3 h-3" />
                  Reset
                </button>
                <button
                  onClick={() => handleToggleActive(target)}
                  className="px-2.5 py-1.5 rounded-lg text-[10px] text-secondary-text bg-white/[0.04] border border-border hover:border-glow/40"
                  title={target.is_active ? 'Disable' : 'Enable'}
                >
                  {target.is_active ? 'Disable' : 'Enable'}
                </button>
                <button
                  onClick={() => handleDelete(target)}
                  className="p-1.5 rounded-lg text-muted bg-white/[0.04] border border-border hover:text-error hover:border-error/40"
                  title="Delete user"
                >
                  <Trash2 className="w-3 h-3" />
                </button>
              </div>
            ))}
          </div>
        )}
      </div>

      {resetFor && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-6">
          <div className="glass-card p-6 w-full max-w-sm space-y-4 rounded-2xl">
            <p className="text-sm font-medium text-white">Reset password</p>
            <input
              type="password"
              autoFocus
              minLength={8}
              placeholder="New password (min 8)"
              value={resetPassword}
              onChange={(e) => setResetPassword(e.target.value)}
              className="w-full glass-input rounded-xl px-3 py-2.5 text-sm text-white placeholder:text-muted focus:outline-none focus:border-primary/50"
            />
            <div className="flex gap-2">
              <button
                onClick={() => handleReset({ id: resetFor })}
                className="flex-1 flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl text-xs font-medium gradient-btn text-white"
              >
                <Save className="w-3.5 h-3.5" /> Save
              </button>
              <button
                onClick={() => {
                  setResetFor(null);
                  setResetPassword('');
                }}
                className="px-4 py-2.5 rounded-xl text-xs text-muted bg-white/[0.04] border border-border"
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
    <div className="space-y-6">
      <form onSubmit={handleCreate} className="p-4 rounded-2xl bg-white/[0.04] border border-border space-y-3">
        <p className="text-[10px] uppercase tracking-widest text-muted">Create workspace</p>
        <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
          <input
            required
            placeholder="workspace-key"
            value={form.name}
            onChange={(e) => setForm({ ...form, name: e.target.value })}
            className="glass-input rounded-xl px-3 py-2 text-xs text-white placeholder:text-muted focus:outline-none focus:border-primary/50"
          />
          <input
            placeholder="Display name"
            value={form.display_name}
            onChange={(e) => setForm({ ...form, display_name: e.target.value })}
            className="glass-input rounded-xl px-3 py-2 text-xs text-white placeholder:text-muted focus:outline-none focus:border-primary/50"
          />
          <input
            placeholder="Description"
            value={form.description}
            onChange={(e) => setForm({ ...form, description: e.target.value })}
            className="glass-input rounded-xl px-3 py-2 text-xs text-white placeholder:text-muted focus:outline-none focus:border-primary/50"
          />
          <button
            type="submit"
            className="flex items-center justify-center gap-2 px-4 py-2 rounded-xl text-xs font-medium gradient-btn text-white"
          >
            <Plus className="w-3.5 h-3.5" /> Create
          </button>
        </div>
      </form>

      <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
        {workspaces.map((workspace) => (
          <div key={workspace.name} className="rounded-2xl bg-white/[0.04] border border-border p-4 space-y-3">
            <div className="flex items-center justify-between">
              <div>
                <p className="text-sm font-medium text-white">{workspace.display_name || workspace.name}</p>
                <p className="text-[11px] text-muted">
                  {workspace.name} · {workspace.description || 'No description'}
                </p>
              </div>
              <div className="flex items-center gap-1.5">
                <span
                  className={`text-[10px] px-2 py-1 rounded-full ${
                    workspace.is_isolated ? 'bg-success/15 text-success' : 'bg-glow/15 text-glow'
                  }`}
                >
                  {workspace.is_isolated ? 'isolated' : 'shared'}
                </span>
                <button
                  onClick={() => handleToggleIsolated(workspace)}
                  className="p-1.5 rounded-lg text-muted bg-white/[0.04] border border-border hover:text-glow hover:border-glow/40"
                  title="Toggle isolation"
                >
                  <RefreshCw className="w-3 h-3" />
                </button>
                <button
                  onClick={() => handleDelete(workspace.name)}
                  disabled={workspace.name === 'enterprise' || workspace.name === 'upload'}
                  className="p-1.5 rounded-lg text-muted bg-white/[0.04] border border-border hover:text-error hover:border-error/40 disabled:opacity-30"
                  title="Delete workspace"
                >
                  <Trash2 className="w-3 h-3" />
                </button>
              </div>
            </div>

            <div className="flex items-center gap-2">
              <select
                className="flex-1 glass-input rounded-xl px-3 py-2 text-xs text-white focus:outline-none"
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
                className="p-2 rounded-lg text-muted bg-white/[0.04] border border-border hover:text-primary"
                title="Refresh members"
              >
                <RefreshCw className="w-3 h-3" />
              </button>
            </div>

            {members[workspace.name]?.length > 0 && (
              <div className="flex flex-wrap gap-1.5">
                {members[workspace.name].map((m) => (
                  <span
                    key={m.user_id}
                    className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-[10px] bg-white/[0.04] border border-border text-secondary-text"
                  >
                    {m.email} <span className="text-primary capitalize">({m.role})</span>
                    <button
                      onClick={() => handleRemoveMember(workspace.name, m.user_id)}
                      className="text-muted hover:text-error"
                      title="Remove member"
                    >
                      <Trash2 className="w-2.5 h-2.5" />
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
  const [connectors, setConnectors] = useState([]);
  const [workspaces, setWorkspaces] = useState([]);
  const [running, setRunning] = useState(null);
  const [form, setForm] = useState({ name: '', connector_type: 'local_folder', workspace: 'enterprise', config: '' });

  const fetchAll = useCallback(async () => {
    try {
      const [conns, ws] = await Promise.all([listConnectors(), listWorkspaces()]);
      setConnectors(conns);
      setWorkspaces(ws);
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

  const parseConfig = () => {
    try {
      const parsed = form.config.trim() ? JSON.parse(form.config) : {};
      if (typeof parsed !== 'object' || Array.isArray(parsed)) throw new Error('config must be an object');
      return parsed;
    } catch (error) {
      throw new Error(`Invalid config JSON: ${error.message}`);
    }
  };

  const handleCreate = async (e) => {
    e.preventDefault();
    try {
      const config = parseConfig();
      await createConnector({ name: form.name, connector_type: form.connector_type, workspace: form.workspace, config });
      toast.success('Connector created');
      setForm({ name: '', connector_type: 'local_folder', workspace: 'enterprise', config: '' });
      await fetchAll();
    } catch (error) {
      toast.error(error.message);
    }
  };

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

  return (
    <div className="space-y-6">
      <form onSubmit={handleCreate} className="p-4 rounded-2xl bg-white/[0.04] border border-border space-y-3">
        <p className="text-[10px] uppercase tracking-widest text-muted">Create connector</p>
        <div className="grid grid-cols-1 md:grid-cols-4 gap-3">
          <input
            required
            placeholder="Connector name"
            value={form.name}
            onChange={(e) => setForm({ ...form, name: e.target.value })}
            className="glass-input rounded-xl px-3 py-2 text-xs text-white placeholder:text-muted focus:outline-none focus:border-primary/50"
          />
          <select
            value={form.connector_type}
            onChange={(e) => setForm({ ...form, connector_type: e.target.value })}
            className="glass-input rounded-xl px-3 py-2 text-xs text-white focus:outline-none"
          >
            <option value="local_folder" className="bg-background">local_folder</option>
            <option value="git" className="bg-background">git</option>
          </select>
          <select
            value={form.workspace}
            onChange={(e) => setForm({ ...form, workspace: e.target.value })}
            className="glass-input rounded-xl px-3 py-2 text-xs text-white focus:outline-none"
          >
            {workspaces.map((ws) => (
              <option key={ws.name} value={ws.name} className="bg-background">
                {ws.name}
              </option>
            ))}
          </select>
          <button
            type="submit"
            className="flex items-center justify-center gap-2 px-4 py-2 rounded-xl text-xs font-medium gradient-btn text-white"
          >
            <Plus className="w-3.5 h-3.5" /> Create
          </button>
        </div>
        <textarea
          placeholder='Config JSON, e.g. {"path": "/absolute/folder"} for local_folder, or {"repo": "https://github.com/org/repo.git", "branch": "main"} for git'
          value={form.config}
          onChange={(e) => setForm({ ...form, config: e.target.value })}
          rows={2}
          className="w-full glass-input rounded-xl px-3 py-2 text-xs text-white placeholder:text-muted focus:outline-none focus:border-primary/50 resize-none"
        />
      </form>

      {connectors.length === 0 ? (
        <p className="text-xs text-muted text-center py-8">No connectors yet. Create one to ingest a folder or repository.</p>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {connectors.map((connector) => (
            <div key={connector.id} className="rounded-2xl bg-white/[0.04] border border-border p-4 space-y-2">
              <div className="flex items-center justify-between">
                <div className="flex items-center gap-2 min-w-0">
                  <Plug className="w-4 h-4 text-primary flex-shrink-0" />
                  <p className="text-sm font-medium text-white truncate">{connector.name}</p>
                </div>
                <div className="flex items-center gap-1.5">
                  <button
                    onClick={() => handleRun(connector)}
                    disabled={running === connector.id || connector.status === 'running'}
                    className="flex items-center gap-1.5 px-2.5 py-1.5 rounded-lg text-[10px] text-white bg-primary/20 border border-primary/30 hover:bg-primary/30 disabled:opacity-50"
                  >
                    {running === connector.id || connector.status === 'running' ? (
                      <RefreshCw className="w-3 h-3 animate-spin" />
                    ) : (
                      <Play className="w-3 h-3" />
                    )}
                    Run
                  </button>
                  <button
                    onClick={() => handleDelete(connector)}
                    className="p-1.5 rounded-lg text-muted bg-white/[0.04] border border-border hover:text-error hover:border-error/40"
                    title="Delete connector"
                  >
                    <Trash2 className="w-3 h-3" />
                  </button>
                </div>
              </div>
              <p className="text-[11px] text-muted">
                {connector.type} · workspace: {connector.workspace}
              </p>
              <div className="flex items-center gap-2 text-[11px]">
                <span
                  className={`px-2 py-0.5 rounded-full capitalize ${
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
              {connector.error && <p className="text-[11px] text-error">{connector.error}</p>}
            </div>
          ))}
        </div>
      )}
    </div>
  );
};

const LogTable = ({ rows, columns, render }) => (
  <div className="rounded-2xl bg-white/[0.04] border border-border overflow-hidden">
    <div className="px-4 py-3 border-b border-border flex items-center gap-2">
      <ScrollText className="w-3.5 h-3.5 text-primary" />
      <p className="text-xs font-medium text-white">{rows.length} entries</p>
    </div>
    <div className="max-h-[480px] overflow-y-auto divide-y divide-border">
      {rows.length === 0 ? (
        <p className="text-xs text-muted text-center py-8">No entries</p>
      ) : (
        rows.map((row, index) => (
          <div key={`${index}-${row.id || row.created_at}`} className="px-4 py-3 space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              {columns.map((column) => (
                <span key={column.key} className="text-[11px]">
                  {render(row, column)}
                </span>
              ))}
            </div>
            {row.detail && (
              <pre className="text-[10px] text-muted whitespace-pre-wrap break-all font-mono">
                {typeof row.detail === 'string' ? row.detail : JSON.stringify(row.detail, null, 2)}
              </pre>
            )}
          </div>
        ))
      )}
    </div>
  </div>
);

const auditColumns = [
  { key: 'created_at', label: 'time', class: 'text-muted' },
  { key: 'action', label: 'action', class: 'text-white font-medium' },
  { key: 'user_id', label: 'user', class: 'text-muted' },
  { key: 'resource_type', label: 'resource', class: 'text-glow capitalize' },
  { key: 'ip', label: 'ip', class: 'text-muted' },
];

const agentColumns = [
  { key: 'created_at', label: 'time', class: 'text-muted' },
  { key: 'conversation_id', label: 'conversation', class: 'text-muted' },
  { key: 'agent_action', label: 'action', class: 'text-white font-medium' },
  { key: 'risk_level', label: 'risk', class: '' },
  { key: 'confidence', label: 'confidence', class: 'text-muted' },
  { key: 'citations_count', label: 'citations', class: 'text-muted' },
];

const emailColumns = [
  { key: 'created_at', label: 'time', class: 'text-muted' },
  { key: 'action', label: 'action', class: 'text-white font-medium' },
  { key: 'recipients', label: 'to', class: 'text-muted' },
  { key: 'subject', label: 'subject', class: 'text-muted' },
  { key: 'status', label: 'status', class: '' },
];

const EvaluationTab = () => {
  // ── Global & Independent Loading / Error States ──
  const [initialLoading, setInitialLoading] = useState(true);
  const [summary, setSummary] = useState(null);
  const [summaryLoading, setSummaryLoading] = useState(false);
  const [summaryError, setSummaryError] = useState(null);

  const [datasetData, setDatasetData] = useState(null);
  const [datasetLoading, setDatasetLoading] = useState(false);
  const [datasetError, setDatasetError] = useState(null);

  const [runs, setRuns] = useState([]);
  const [selectedRunId, setSelectedRunId] = useState(null);
  const [benchmarkStatus, setBenchmarkStatus] = useState(null);
  const [benchmarkRecords, setBenchmarkRecords] = useState([]);
  const [benchmarkLoading, setBenchmarkLoading] = useState(false);
  const [benchmarkRecordsLoading, setBenchmarkRecordsLoading] = useState(false);
  const [benchmarkError, setBenchmarkError] = useState(null);
  const [isRunning, setIsRunning] = useState(false);

  const [liveResults, setLiveResults] = useState([]);
  const [liveTotal, setLiveTotal] = useState(0);
  const [liveLoading, setLiveLoading] = useState(false);
  const [liveError, setLiveError] = useState(null);

  // Cached benchmark records by run_id
  const recordsCache = useState(() => ({}))[0];

  // ── Modals / Interactive States ──
  const [selectedResult, setSelectedResult] = useState(null);
  const [showResultModal, setShowResultModal] = useState(false);
  const [expandedQuestionId, setExpandedQuestionId] = useState(null);

  // ── Test Questions Filtering & Pagination ──
  const [searchQuery, setSearchQuery] = useState('');
  const [categoryFilter, setCategoryFilter] = useState('all');
  const [difficultyFilter, setDifficultyFilter] = useState('all');
  const [gtFilter, setGtFilter] = useState('all');
  const [evalFilter, setEvalFilter] = useState('all');
  const [questionPage, setQuestionPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);

  // ── Best Run Selection (Rule 8) ──
  const selectBestRun = useCallback((runsList) => {
    if (!runsList || !runsList.length) return null;
    const completed = runsList.find((r) => r.status === 'completed');
    if (completed) return completed;
    const withFailures = runsList.find((r) => r.status === 'completed_with_failures');
    if (withFailures) return withFailures;
    return runsList[0];
  }, []);

  // ── 1. Fetch Test Questions Dataset ──
  const fetchDataset = useCallback(async () => {
    setDatasetLoading(true);
    setDatasetError(null);
    try {
      const data = await getEvaluationDataset();
      setDatasetData(data);
    } catch (err) {
      console.error('Failed to load test questions dataset:', err);
      setDatasetError(err.message || 'Unable to load test questions.');
    } finally {
      setDatasetLoading(false);
    }
  }, []);

  // ── 2. Fetch Evaluation Summary ──
  const fetchSummary = useCallback(async () => {
    setSummaryLoading(true);
    setSummaryError(null);
    try {
      const data = await adminEvaluationSummary();
      setSummary(data);
    } catch (err) {
      console.error('Failed to load evaluation summary:', err);
      setSummaryError(err.message || 'Unable to load evaluation summary.');
    } finally {
      setSummaryLoading(false);
    }
  }, []);

  // ── 3. Fetch Live Results ──
  const fetchLive = useCallback(async () => {
    setLiveLoading(true);
    setLiveError(null);
    try {
      const data = await adminEvaluationResults(50);
      setLiveResults(data?.live_results || []);
      setLiveTotal(data?.live_total || data?.live_results?.length || 0);
    } catch (err) {
      console.error('Failed to load live evaluation:', err);
      setLiveError(err.message || 'Unable to load live evaluation.');
    } finally {
      setLiveLoading(false);
    }
  }, []);

  // ── 4. Fetch Benchmark Records for a Specific Run ──
  const loadBenchmarkRecordsForRun = useCallback(async (runId) => {
    if (!runId) return;
    if (recordsCache[runId]) {
      setBenchmarkRecords(recordsCache[runId]);
      return;
    }

    setBenchmarkRecordsLoading(true);
    try {
      const statusData = await adminBenchmarkStatus(runId);
      setBenchmarkStatus(statusData);

      const recordIds = Object.values(statusData?.questions || {})
        .map((q) => q.record_id)
        .filter(Boolean);

      if (recordIds.length === 0) {
        setBenchmarkRecords([]);
        recordsCache[runId] = [];
        return;
      }

      // Fetch in chunks of 5 to avoid overwhelming connection pool
      const loaded = [];
      const chunkSize = 5;
      for (let i = 0; i < recordIds.length; i += chunkSize) {
        const chunk = recordIds.slice(i, i + chunkSize);
        const chunkRes = await Promise.allSettled(chunk.map((rid) => adminBenchmarkResult(rid)));
        for (const res of chunkRes) {
          if (res.status === 'fulfilled' && res.value && !res.value.error) {
            loaded.push(res.value);
          }
        }
      }

      recordsCache[runId] = loaded;
      setBenchmarkRecords(loaded);
    } catch (err) {
      console.error(`Failed to load benchmark records for ${runId}:`, err);
    } finally {
      setBenchmarkRecordsLoading(false);
    }
  }, [recordsCache]);

  // ── 5. Fetch Benchmark Runs ──
  const fetchBenchmark = useCallback(async () => {
    setBenchmarkLoading(true);
    setBenchmarkError(null);
    try {
      const runsData = await adminBenchmarkRuns();
      const runList = runsData?.runs || [];
      setRuns(runList);

      const bestRun = selectBestRun(runList);
      if (bestRun) {
        setSelectedRunId((prev) => prev || bestRun.run_id);
        setIsRunning(bestRun.status === 'running');
        await loadBenchmarkRecordsForRun(bestRun.run_id);
      }
    } catch (err) {
      console.error('Failed to load benchmark evaluation:', err);
      setBenchmarkError(err.message || 'Unable to load benchmark evaluation.');
    } finally {
      setBenchmarkLoading(false);
    }
  }, [selectBestRun, loadBenchmarkRecordsForRun]);

  // ── Switch Run Handler ──
  const handleSelectRun = useCallback((runId) => {
    setSelectedRunId(runId);
    const targetRun = runs.find((r) => r.run_id === runId);
    setIsRunning(targetRun?.status === 'running');
    loadBenchmarkRecordsForRun(runId);
  }, [runs, loadBenchmarkRecordsForRun]);

  // ── Initial Load Coordinator ──
  useEffect(() => {
    let mounted = true;
    const runInitialLoad = async () => {
      setInitialLoading(true);
      await Promise.allSettled([
        fetchDataset(),
        fetchSummary(),
        fetchLive(),
        fetchBenchmark(),
      ]);
      if (mounted) {
        setInitialLoading(false);
      }
    };
    runInitialLoad();
    return () => {
      mounted = false;
    };
  }, [fetchDataset, fetchSummary, fetchLive, fetchBenchmark]);

  // ── Live Query Polling (Every 5 seconds) ──
  useEffect(() => {
    const interval = setInterval(async () => {
      try {
        const latest = await adminEvaluationResults(50);
        if (latest?.live_results) {
          setLiveResults(latest.live_results);
          setLiveTotal(latest.live_total || latest.live_results.length);
        }
      } catch (err) {
        // Silent poll error logging
      }
    }, 5000);
    return () => clearInterval(interval);
  }, []);

  // ── Benchmark Polling when running ──
  useEffect(() => {
    if (!isRunning || !selectedRunId) return;
    const interval = setInterval(async () => {
      try {
        const status = await adminBenchmarkStatus(selectedRunId);
        setBenchmarkStatus(status);
        if (status?.status === 'completed' || status?.status === 'failed' || status?.status === 'completed_with_failures') {
          setIsRunning(false);
          loadBenchmarkRecordsForRun(selectedRunId);
          fetchSummary();
        }
      } catch (err) {
        console.error('Error polling benchmark status:', err);
      }
    }, 2500);
    return () => clearInterval(interval);
  }, [isRunning, selectedRunId, loadBenchmarkRecordsForRun, fetchSummary]);

  const handleStartBenchmark = async () => {
    try {
      const result = await adminStartBenchmark();
      if (result.error) {
        toast.error(result.error);
        return;
      }
      toast.success(`Benchmark started: ${result.run_id}`);
      setSelectedRunId(result.run_id);
      setIsRunning(true);
      fetchBenchmark();
    } catch (err) {
      toast.error(`Failed to start benchmark: ${err.message}`);
    }
  };

  // ── Active Selected Run Object ──
  const activeRun = runs.find((r) => r.run_id === selectedRunId) || (runs.length ? runs[0] : null);

  // ── Compute Real Benchmark Metrics from Loaded Records ──
  const computedBenchmarkMetrics = useMemo(() => {
    const metricDefs = [
      { key: 'faithfulness', label: 'Faithfulness', isLatency: false },
      { key: 'answer_relevancy', label: 'Answer Relevancy', isLatency: false },
      { key: 'context_precision', label: 'Context Precision', isLatency: false },
      { key: 'context_recall', label: 'Context Recall', isLatency: false },
      { key: 'citation_correctness', label: 'Citation Correctness', isLatency: false },
      { key: 'response_latency', label: 'Response Latency', isLatency: true },
    ];

    if (!benchmarkRecords || benchmarkRecords.length === 0) {
      return metricDefs.map((m) => ({
        metric_name: m.key,
        label: m.label,
        average_score: null,
        computed_count: 0,
        not_applicable_count: 0,
        isLatency: m.isLatency,
      }));
    }

    return metricDefs.map(({ key, label, isLatency }) => {
      let sum = 0;
      let computedCount = 0;
      let naCount = 0;

      for (const rec of benchmarkRecords) {
        const m = rec.metrics?.find((item) => (item.metric_name || item.name) === key);
        if (!m || m.status === 'not_applicable' || m.score === null) {
          naCount++;
        } else if (m.status === 'computed' && typeof m.score === 'number') {
          sum += m.score;
          computedCount++;
        }
      }

      return {
        metric_name: key,
        label,
        average_score: computedCount > 0 ? sum / computedCount : null,
        computed_count: computedCount,
        not_applicable_count: naCount,
        isLatency,
      };
    });
  }, [benchmarkRecords]);

  // ── Compute Category Performance from Records ──
  const categoryPerformance = useMemo(() => {
    if (!benchmarkRecords || benchmarkRecords.length === 0) return {};
    const categories = {};

    for (const rec of benchmarkRecords) {
      const cat = rec.category || 'General';
      if (!categories[cat]) {
        categories[cat] = {
          total: 0,
          evaluated: 0,
          metrics: {
            faithfulness: { scores: [], count: 0, na: 0 },
            answer_relevancy: { scores: [], count: 0, na: 0 },
            context_precision: { scores: [], count: 0, na: 0 },
            context_recall: { scores: [], count: 0, na: 0 },
            citation_correctness: { scores: [], count: 0, na: 0 },
            response_latency: { scores: [], count: 0, na: 0 },
          },
        };
      }
      categories[cat].total += 1;
      categories[cat].evaluated += 1;

      for (const m of rec.metrics || []) {
        const mKey = m.metric_name || m.name || m.metricName;
        if (categories[cat].metrics[mKey]) {
          if (m.status === 'computed' && typeof m.score === 'number') {
            categories[cat].metrics[mKey].scores.push(m.score);
            categories[cat].metrics[mKey].count += 1;
          } else if (m.status === 'not_applicable') {
            categories[cat].metrics[mKey].na += 1;
          }
        }
      }
    }

    for (const cat of Object.keys(categories)) {
      for (const mKey of Object.keys(categories[cat].metrics)) {
        const item = categories[cat].metrics[mKey];
        item.average = item.scores.length ? item.scores.reduce((a, b) => a + b, 0) / item.scores.length : null;
      }
    }

    return categories;
  }, [benchmarkRecords]);

  // ── Helpers for Formatting Scores & Status ──
  const formatMetric = (val, isLatency = false) => {
    if (val === null || val === undefined) return 'N/A';
    if (isLatency) {
      return val >= 1000 ? `${(val / 1000).toFixed(1)}s` : `${val.toFixed(0)} ms`;
    }
    return `${(val * 100).toFixed(1)}%`;
  };

  const getMetricColor = (val, isLatency = false) => {
    if (val === null || val === undefined) return 'text-muted';
    if (isLatency) return 'text-primary';
    if (val >= 0.8) return 'text-success';
    if (val >= 0.6) return 'text-glow';
    return 'text-secondary';
  };

  const getMetricBarColor = (val, isLatency = false) => {
    if (val === null || val === undefined) return 'bg-white/10';
    if (isLatency) return 'bg-primary';
    if (val >= 0.8) return 'bg-success';
    if (val >= 0.6) return 'bg-glow';
    return 'bg-secondary';
  };

  // ── Test Questions Filtering & Pagination Logic ──
  const allQuestions = datasetData?.questions || [];
  const distinctCategories = useMemo(() => {
    return Array.from(new Set(allQuestions.map((q) => q.category).filter(Boolean))).sort();
  }, [allQuestions]);

  // Map question evaluation status against selected run
  const runQuestionsMap = benchmarkStatus?.questions || {};
  const runRecordsMap = useMemo(() => {
    const map = {};
    for (const rec of benchmarkRecords) {
      if (rec.question_id) map[rec.question_id] = rec;
    }
    return map;
  }, [benchmarkRecords]);

  const filteredQuestions = useMemo(() => {
    return allQuestions.filter((q) => {
      // Search text filter
      if (searchQuery.trim()) {
        const term = searchQuery.toLowerCase();
        const matchesText =
          q.id?.toLowerCase().includes(term) ||
          q.question?.toLowerCase().includes(term) ||
          q.category?.toLowerCase().includes(term);
        if (!matchesText) return false;
      }

      // Category filter
      if (categoryFilter !== 'all' && q.category !== categoryFilter) return false;

      // Difficulty filter
      if (difficultyFilter !== 'all' && (q.difficulty || 'easy').toLowerCase() !== difficultyFilter) return false;

      // Ground truth status filter
      if (gtFilter === 'verified' && (q.is_unanswerable || !q.ground_truth || q.ground_truth_status === 'unverified')) return false;
      if (gtFilter === 'not_answerable' && !q.is_unanswerable && q.ground_truth) return false;

      // Run eval status filter
      if (evalFilter !== 'all') {
        const qStatus = runQuestionsMap[q.id]?.status || (runRecordsMap[q.id] ? 'completed' : 'pending');
        if (evalFilter === 'completed' && qStatus !== 'completed') return false;
        if (evalFilter === 'failed' && qStatus !== 'failed' && qStatus !== 'timeout') return false;
        if (evalFilter === 'pending' && qStatus === 'completed') return false;
      }

      return true;
    });
  }, [allQuestions, searchQuery, categoryFilter, difficultyFilter, gtFilter, evalFilter, runQuestionsMap, runRecordsMap]);

  const totalPages = Math.max(1, Math.ceil(filteredQuestions.length / pageSize));
  const paginatedQuestions = useMemo(() => {
    const start = (questionPage - 1) * pageSize;
    return filteredQuestions.slice(start, start + pageSize);
  }, [filteredQuestions, questionPage, pageSize]);

  // Total Overview counts (REAL existing data)
  const totalQuestionsCount = summary?.total_questions || allQuestions.length || 0;
  const verifiedQuestionsCount = summary?.verified ?? allQuestions.filter((q) => q.ground_truth && !q.is_unanswerable).length;
  const notAnswerableCount = summary?.not_answerable ?? allQuestions.filter((q) => q.is_unanswerable || !q.ground_truth).length;
  const evaluatedCount = activeRun?.completed ?? summary?.evaluated ?? benchmarkRecords.length ?? 0;
  const pendingCount = summary?.pending ?? Math.max(0, verifiedQuestionsCount - evaluatedCount);
  const completedBenchmarkCount = activeRun?.completed ?? benchmarkRecords.length ?? 0;
  const failedBenchmarkCount = activeRun?.failed ?? 0;
  const timeoutBenchmarkCount = activeRun?.timeout ?? 0;

  // Initial spinner state (only shown briefly until data is fetched)
  if (initialLoading) {
    return (
      <div className="flex flex-col items-center justify-center py-24 space-y-4">
        <RefreshCw className="w-8 h-8 text-primary animate-spin" />
        <p className="text-sm font-medium text-white">Loading evaluation analytics & test dataset…</p>
      </div>
    );
  }

  return (
    <div className="space-y-8 pb-12">
      {/* ── SECTION A: EVALUATION OVERVIEW ── */}
      <div>
        <div className="flex items-center justify-between mb-3">
          <div>
            <h2 className="text-sm font-semibold text-white uppercase tracking-wider flex items-center gap-2">
              <BarChart3 className="w-4 h-4 text-primary" /> Evaluation Overview
            </h2>
            <p className="text-xs text-muted">Complete dataset health, benchmark progress, and evaluation metrics</p>
          </div>
          <button
            onClick={() => {
              fetchSummary();
              fetchBenchmark();
              fetchLive();
              fetchDataset();
            }}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs text-muted bg-white/[0.04] border border-border hover:text-white hover:bg-white/[0.08] transition-colors"
          >
            <RefreshCw className="w-3.5 h-3.5" /> Refresh
          </button>
        </div>

        {summaryError && (
          <div className="p-3 mb-3 rounded-xl bg-error/10 border border-error/30 flex items-center justify-between gap-4">
            <span className="text-xs text-error">{summaryError}</span>
            <button onClick={fetchSummary} className="px-3 py-1 rounded text-xs gradient-btn text-white">
              Retry
            </button>
          </div>
        )}

        <div className="grid grid-cols-2 sm:grid-cols-4 lg:grid-cols-8 gap-3">
          <StatCard icon={ScrollText} label="Total Questions" value={totalQuestionsCount} accent="text-primary" />
          <StatCard icon={CheckCircle} label="With Ground Truth" value={verifiedQuestionsCount} accent="text-success" />
          <StatCard icon={XCircle} label="Not Answerable" value={notAnswerableCount} accent="text-error" />
          <StatCard icon={Bot} label="Evaluated" value={evaluatedCount} accent="text-glow" />
          <StatCard icon={Clock} label="Pending" value={pendingCount} accent="text-muted" />
          <StatCard icon={CheckCircle} label="Benchmark Completed" value={completedBenchmarkCount} accent="text-success" />
          <StatCard icon={XCircle} label="Benchmark Failed" value={failedBenchmarkCount} accent="text-error" />
          <StatCard icon={AlertCircle} label="Timed Out" value={timeoutBenchmarkCount} accent="text-secondary" />
        </div>
      </div>

      {/* ── SECTION B: TEST QUESTIONS ── */}
      <div className="p-5 rounded-2xl bg-white/[0.04] border border-border space-y-4">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div>
            <h2 className="text-sm font-semibold text-white uppercase tracking-wider flex items-center gap-2">
              <ScrollText className="w-4 h-4 text-primary" /> Test Questions
            </h2>
            <p className="text-xs text-muted">
              Authoritative test questions from evaluation dataset ({allQuestions.length} items loaded)
            </p>
          </div>
          <div className="flex items-center gap-2">
            <span className="text-xs text-muted">
              Showing {filteredQuestions.length} matching questions
            </span>
          </div>
        </div>

        {datasetError ? (
          <div className="p-4 rounded-xl bg-error/10 border border-error/30 flex items-center justify-between">
            <p className="text-xs text-error">Unable to load test questions: {datasetError}</p>
            <button onClick={fetchDataset} className="px-3 py-1.5 rounded-lg text-xs gradient-btn text-white">
              Retry Test Questions
            </button>
          </div>
        ) : (
          <>
            {/* Filter toolbar */}
            <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-5 gap-2.5">
              <div className="relative">
                <Search className="w-3.5 h-3.5 absolute left-3 top-1/2 -translate-y-1/2 text-muted" />
                <input
                  type="text"
                  placeholder="Search questions or ID…"
                  value={searchQuery}
                  onChange={(e) => {
                    setSearchQuery(e.target.value);
                    setQuestionPage(1);
                  }}
                  className="w-full pl-8 pr-3 py-1.5 text-xs rounded-xl bg-white/[0.02] border border-border text-white placeholder-muted focus:outline-none focus:border-primary/50"
                />
              </div>

              <select
                value={categoryFilter}
                onChange={(e) => {
                  setCategoryFilter(e.target.value);
                  setQuestionPage(1);
                }}
                className="px-3 py-1.5 text-xs rounded-xl bg-surface border border-border text-white focus:outline-none focus:border-primary/50"
              >
                <option value="all">All Categories ({distinctCategories.length})</option>
                {distinctCategories.map((cat) => (
                  <option key={cat} value={cat}>
                    {cat}
                  </option>
                ))}
              </select>

              <select
                value={difficultyFilter}
                onChange={(e) => {
                  setDifficultyFilter(e.target.value);
                  setQuestionPage(1);
                }}
                className="px-3 py-1.5 text-xs rounded-xl bg-surface border border-border text-white focus:outline-none focus:border-primary/50"
              >
                <option value="all">All Difficulties</option>
                <option value="easy">Easy</option>
                <option value="medium">Medium</option>
                <option value="hard">Hard</option>
              </select>

              <select
                value={gtFilter}
                onChange={(e) => {
                  setGtFilter(e.target.value);
                  setQuestionPage(1);
                }}
                className="px-3 py-1.5 text-xs rounded-xl bg-surface border border-border text-white focus:outline-none focus:border-primary/50"
              >
                <option value="all">All Ground Truth</option>
                <option value="verified">Verified Ground Truth</option>
                <option value="not_answerable">Not Answerable</option>
              </select>

              <select
                value={evalFilter}
                onChange={(e) => {
                  setEvalFilter(e.target.value);
                  setQuestionPage(1);
                }}
                className="px-3 py-1.5 text-xs rounded-xl bg-surface border border-border text-white focus:outline-none focus:border-primary/50"
              >
                <option value="all">All Run Status</option>
                <option value="completed">Completed in Run</option>
                <option value="failed">Failed in Run</option>
                <option value="pending">Pending in Run</option>
              </select>
            </div>

            {/* Questions Table */}
            {filteredQuestions.length === 0 ? (
              <div className="py-8 text-center text-xs text-muted">
                No test questions match your search or filter criteria.
              </div>
            ) : (
              <div className="overflow-x-auto rounded-xl border border-border">
                <table className="w-full text-left text-xs">
                  <thead className="bg-white/[0.03] text-muted border-b border-border">
                    <tr>
                      <th className="py-2.5 px-3 font-medium">ID</th>
                      <th className="py-2.5 px-3 font-medium">Category</th>
                      <th className="py-2.5 px-3 font-medium">Question</th>
                      <th className="py-2.5 px-3 font-medium">Difficulty</th>
                      <th className="py-2.5 px-3 font-medium">Ground Truth Status</th>
                      <th className="py-2.5 px-3 font-medium">Expected Sources</th>
                      <th className="py-2.5 px-3 font-medium">Run Status</th>
                      <th className="py-2.5 px-3 font-medium text-right">Details</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/60">
                    {paginatedQuestions.map((q) => {
                      const runStatus = runQuestionsMap[q.id]?.status || (runRecordsMap[q.id] ? 'completed' : 'pending');
                      const isExpanded = expandedQuestionId === q.id;
                      const hasGT = q.ground_truth && !q.is_unanswerable;

                      return (
                        <Fragment key={q.id}>
                          <tr
                            className={`hover:bg-white/[0.02] transition-colors cursor-pointer ${
                              isExpanded ? 'bg-white/[0.03]' : ''
                            }`}
                            onClick={() => setExpandedQuestionId(isExpanded ? null : q.id)}
                          >
                            <td className="py-2.5 px-3 font-mono font-medium text-white">{q.id}</td>
                            <td className="py-2.5 px-3 text-secondary-text max-w-[150px] truncate" title={q.category}>
                              {q.category}
                            </td>
                            <td className="py-2.5 px-3 text-white max-w-[320px] truncate" title={q.question}>
                              {q.question}
                            </td>
                            <td className="py-2.5 px-3">
                              <span
                                className={`text-[10px] px-2 py-0.5 rounded-full font-medium ${
                                  (q.difficulty || 'easy').toLowerCase() === 'easy'
                                    ? 'bg-success/15 text-success'
                                    : (q.difficulty || '').toLowerCase() === 'medium'
                                    ? 'bg-glow/15 text-glow'
                                    : 'bg-primary/15 text-primary'
                                }`}
                              >
                                {q.difficulty || 'easy'}
                              </span>
                            </td>
                            <td className="py-2.5 px-3">
                              {hasGT ? (
                                <span className="inline-flex items-center gap-1 text-[11px] text-success">
                                  <CheckCircle className="w-3 h-3" /> Verified
                                </span>
                              ) : (
                                <span className="inline-flex items-center gap-1 text-[11px] text-error">
                                  <XCircle className="w-3 h-3" /> Not Answerable
                                </span>
                              )}
                            </td>
                            <td className="py-2.5 px-3 text-muted text-[11px] max-w-[150px] truncate">
                              {q.expected_sources?.length ? q.expected_sources.join(', ') : 'None'}
                            </td>
                            <td className="py-2.5 px-3">
                              <span
                                className={`text-[10px] px-2 py-0.5 rounded-full font-medium ${
                                  runStatus === 'completed'
                                    ? 'bg-success/15 text-success'
                                    : runStatus === 'failed' || runStatus === 'timeout'
                                    ? 'bg-error/15 text-error'
                                    : 'bg-white/10 text-muted'
                                }`}
                              >
                                {runStatus}
                              </span>
                            </td>
                            <td className="py-2.5 px-3 text-right">
                              <button
                                onClick={(e) => {
                                  e.stopPropagation();
                                  setExpandedQuestionId(isExpanded ? null : q.id);
                                }}
                                className="p-1 rounded text-muted hover:text-white"
                              >
                                {isExpanded ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
                              </button>
                            </td>
                          </tr>

                          {/* Expanded question detail drawer */}
                          {isExpanded && (
                            <tr className="bg-white/[0.02]">
                              <td colSpan={8} className="p-4 space-y-3">
                                <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
                                  <div className="p-3 rounded-xl bg-white/[0.02] border border-border space-y-1">
                                    <p className="text-[10px] uppercase tracking-wider text-muted font-semibold">
                                      Full Test Question ({q.id})
                                    </p>
                                    <p className="text-xs text-white whitespace-pre-wrap">{q.question}</p>
                                  </div>

                                  <div className="p-3 rounded-xl bg-white/[0.02] border border-border space-y-1">
                                    <p className="text-[10px] uppercase tracking-wider text-muted font-semibold">
                                      Ground Truth Reference
                                    </p>
                                    <p className="text-xs text-secondary-text whitespace-pre-wrap">
                                      {q.ground_truth || 'None (Declared unanswerable / no ground truth)'}
                                    </p>
                                  </div>
                                </div>

                                <div className="flex flex-wrap items-center gap-4 text-xs text-muted">
                                  <span>
                                    <strong>Category:</strong> {q.category}
                                  </span>
                                  <span>
                                    <strong>Expected Sources:</strong>{' '}
                                    {q.expected_sources?.length ? q.expected_sources.join(', ') : 'None'}
                                  </span>
                                  {q.cross_document !== undefined && (
                                    <span>
                                      <strong>Cross Document:</strong> {q.cross_document ? 'Yes' : 'No'}
                                    </span>
                                  )}
                                  {runRecordsMap[q.id] && (
                                    <button
                                      onClick={() => {
                                        setSelectedResult(runRecordsMap[q.id]);
                                        setShowResultModal(true);
                                      }}
                                      className="ml-auto flex items-center gap-1.5 px-3 py-1 rounded-lg text-xs gradient-btn text-white"
                                    >
                                      <Eye className="w-3.5 h-3.5" /> Inspect Benchmark Evaluation Record
                                    </button>
                                  )}
                                </div>
                              </td>
                            </tr>
                          )}
                        </Fragment>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}

            {/* Pagination Controls */}
            <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pt-2 text-xs text-muted">
              <div className="flex items-center gap-2">
                <span>Rows per page:</span>
                <select
                  value={pageSize}
                  onChange={(e) => {
                    setPageSize(Number(e.target.value));
                    setQuestionPage(1);
                  }}
                  className="px-2 py-1 rounded bg-surface border border-border text-white text-xs"
                >
                  <option value={10}>10</option>
                  <option value={25}>25</option>
                  <option value={50}>50</option>
                </select>
                <span>
                  Showing {Math.min(filteredQuestions.length, (questionPage - 1) * pageSize + 1)} -{' '}
                  {Math.min(filteredQuestions.length, questionPage * pageSize)} of {filteredQuestions.length}
                </span>
              </div>

              <div className="flex items-center gap-2">
                <button
                  disabled={questionPage <= 1}
                  onClick={() => setQuestionPage((p) => Math.max(1, p - 1))}
                  className="p-1.5 rounded-lg bg-white/[0.04] border border-border text-white disabled:opacity-40 disabled:cursor-not-allowed hover:bg-white/[0.08]"
                >
                  <ChevronLeft className="w-4 h-4" />
                </button>
                <span className="text-white font-medium">
                  Page {questionPage} of {totalPages}
                </span>
                <button
                  disabled={questionPage >= totalPages}
                  onClick={() => setQuestionPage((p) => Math.min(totalPages, p + 1))}
                  className="p-1.5 rounded-lg bg-white/[0.04] border border-border text-white disabled:opacity-40 disabled:cursor-not-allowed hover:bg-white/[0.08]"
                >
                  <ChevronRight className="w-4 h-4" />
                </button>
              </div>
            </div>
          </>
        )}
      </div>

      {/* ── SECTION C: BENCHMARK EVALUATION ── */}
      <div className="p-5 rounded-2xl bg-white/[0.04] border border-border space-y-6">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pb-4 border-b border-border">
          <div>
            <h2 className="text-sm font-semibold text-white uppercase tracking-wider flex items-center gap-2">
              <Bot className="w-4 h-4 text-glow" /> Benchmark Evaluation
            </h2>
            <p className="text-xs text-muted">
              Standardized RAG benchmarking against verified ground-truth reference dataset
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            {/* Run Selector Dropdown */}
            {runs.length > 0 && (
              <div className="flex items-center gap-2">
                <span className="text-xs text-muted">Run:</span>
                <select
                  value={selectedRunId || ''}
                  onChange={(e) => handleSelectRun(e.target.value)}
                  className="px-3 py-1.5 text-xs rounded-xl bg-surface border border-border text-white font-mono focus:outline-none focus:border-primary/50"
                >
                  {runs.map((r) => (
                    <option key={r.run_id} value={r.run_id}>
                      {r.run_id} ({r.status === 'completed' ? 'Completed' : r.status}) · {r.completed ?? r.evaluated ?? 0}/{r.total ?? 0}
                    </option>
                  ))}
                </select>
              </div>
            )}

            <button
              onClick={handleStartBenchmark}
              disabled={isRunning}
              className="flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs font-medium gradient-btn text-white disabled:opacity-50"
            >
              <Play className="w-3.5 h-3.5" /> {isRunning ? 'Benchmark Running…' : 'Run Benchmark Evaluation'}
            </button>
          </div>
        </div>

        {benchmarkError && (
          <div className="p-4 rounded-xl bg-error/10 border border-error/30 flex items-center justify-between">
            <p className="text-xs text-error">Unable to load benchmark evaluation: {benchmarkError}</p>
            <button onClick={fetchBenchmark} className="px-3 py-1.5 rounded-lg text-xs gradient-btn text-white">
              Retry
            </button>
          </div>
        )}

        {/* Selected Run Metadata Row */}
        {activeRun && (
          <div className="grid grid-cols-2 sm:grid-cols-4 md:grid-cols-7 gap-3 p-3.5 rounded-xl bg-white/[0.02] border border-border text-xs">
            <div>
              <p className="text-[10px] uppercase text-muted">Status</p>
              <p className={`font-semibold flex items-center gap-1 mt-0.5 ${
                activeRun.status === 'completed'
                  ? 'text-success'
                  : activeRun.status === 'running'
                  ? 'text-glow animate-pulse'
                  : 'text-secondary'
              }`}>
                {activeRun.status === 'completed' ? <CheckCircle className="w-3 h-3" /> : <AlertCircle className="w-3 h-3" />}
                {activeRun.status === 'completed' ? 'Completed' : activeRun.status}
              </p>
            </div>
            <div>
              <p className="text-[10px] uppercase text-muted">Run ID</p>
              <p className="font-mono text-white truncate mt-0.5" title={activeRun.run_id}>
                {activeRun.run_id}
              </p>
            </div>
            <div>
              <p className="text-[10px] uppercase text-muted">Questions</p>
              <p className="font-semibold text-white mt-0.5">
                {activeRun.completed ?? activeRun.evaluated ?? 0} / {activeRun.total ?? 0}
              </p>
            </div>
            <div>
              <p className="text-[10px] uppercase text-muted">Failed / Timeout</p>
              <p className="font-semibold text-error mt-0.5">
                {activeRun.failed ?? 0} / {activeRun.timeout ?? 0}
              </p>
            </div>
            <div>
              <p className="text-[10px] uppercase text-muted">Runtime</p>
              <p className="font-semibold text-white mt-0.5">
                {benchmarkStatus?.wall_time_seconds
                  ? `${benchmarkStatus.wall_time_seconds.toFixed(1)}s`
                  : activeRun.elapsed_seconds != null
                  ? `${activeRun.elapsed_seconds.toFixed(1)}s`
                  : 'N/A'}
              </p>
            </div>
            <div>
              <p className="text-[10px] uppercase text-muted">Throughput</p>
              <p className="font-semibold text-white mt-0.5">
                {benchmarkStatus?.performance?.questions_per_minute != null
                  ? `${benchmarkStatus.performance.questions_per_minute.toFixed(2)} q/min`
                  : 'N/A'}
              </p>
            </div>
            <div>
              <p className="text-[10px] uppercase text-muted">Concurrency</p>
              <p className="font-semibold text-white mt-0.5">
                {activeRun.effective_concurrency || benchmarkStatus?.effective_concurrency || 1} workers
              </p>
            </div>
          </div>
        )}

        {/* Benchmark Metric Cards */}
        <div>
          <div className="flex items-center justify-between mb-3">
            <p className="text-xs uppercase tracking-wider text-muted font-medium">Evaluation Scores</p>
            {benchmarkRecordsLoading && (
              <span className="flex items-center gap-1 text-[11px] text-muted">
                <RefreshCw className="w-3 h-3 animate-spin text-primary" /> Loading individual records…
              </span>
            )}
          </div>

          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
            {computedBenchmarkMetrics.map((m) => (
              <div key={m.metric_name} className="p-3.5 rounded-xl bg-white/[0.02] border border-border space-y-1">
                <p className="text-[10px] uppercase tracking-wider text-muted font-medium truncate" title={m.label}>
                  {m.label}
                </p>
                <p className={`text-xl font-bold ${getMetricColor(m.average_score, m.isLatency)}`}>
                  {formatMetric(m.average_score, m.isLatency)}
                </p>
                <p className="text-[10px] text-muted">
                  {m.computed_count} evaluated
                  {m.not_applicable_count > 0 && ` · ${m.not_applicable_count} N/A`}
                </p>
              </div>
            ))}
          </div>
        </div>

        {/* ── SECTION D: BENCHMARK SCORE COMPARISON ── */}
        <div className="p-4 rounded-xl bg-white/[0.02] border border-border space-y-3">
          <p className="text-xs uppercase tracking-wider text-muted font-semibold">
            Benchmark Score Comparison
          </p>
          <div className="space-y-2.5">
            {computedBenchmarkMetrics.map((m) => {
              const pct = m.isLatency
                ? Math.min(100, Math.max(10, (m.average_score || 0) / 1000))
                : m.average_score != null
                ? m.average_score * 100
                : 0;
              return (
                <div key={m.metric_name} className="space-y-1">
                  <div className="flex items-center justify-between text-xs">
                    <span className="text-secondary-text font-medium">{m.label}</span>
                    <span className={`font-semibold font-mono ${getMetricColor(m.average_score, m.isLatency)}`}>
                      {formatMetric(m.average_score, m.isLatency)}
                    </span>
                  </div>
                  <div className="w-full bg-white/[0.06] rounded-full h-2">
                    <div
                      className={`h-2 rounded-full transition-all ${getMetricBarColor(m.average_score, m.isLatency)}`}
                      style={{ width: `${Math.min(100, Math.max(2, pct))}%` }}
                    />
                  </div>
                </div>
              );
            })}
          </div>
        </div>

        {/* ── SECTION F: CATEGORY PERFORMANCE ── */}
        {Object.keys(categoryPerformance).length > 0 && (
          <div className="space-y-3 pt-2">
            <p className="text-xs uppercase tracking-wider text-muted font-semibold">
              Category Performance
            </p>
            <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
              {Object.entries(categoryPerformance).map(([catName, catData]) => (
                <div key={catName} className="p-3.5 rounded-xl bg-white/[0.02] border border-border space-y-2.5">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-semibold text-white">{catName}</span>
                    <span className="text-[10px] text-muted">
                      {catData.evaluated} / {catData.total} evaluated
                    </span>
                  </div>

                  <div className="grid grid-cols-2 sm:grid-cols-3 gap-2 text-[10px]">
                    {Object.entries(catData.metrics).map(([mKey, mVal]) => {
                      const isLat = mKey === 'response_latency';
                      const label = mKey.replace(/_/g, ' ');
                      return (
                        <div key={mKey} className="p-1.5 rounded-lg bg-white/[0.01] border border-border/50 flex flex-col justify-between">
                          <span className="text-muted capitalize truncate" title={label}>
                            {label}
                          </span>
                          <span className={`font-medium font-mono text-[11px] mt-0.5 ${getMetricColor(mVal.average, isLat)}`}>
                            {formatMetric(mVal.average, isLat)}
                          </span>
                        </div>
                      );
                    })}
                  </div>
                </div>
              ))}
            </div>
          </div>
        )}

        {/* ── SECTION E: BENCHMARK QUESTION RESULTS ── */}
        <div className="space-y-3 pt-2">
          <div className="flex items-center justify-between">
            <p className="text-xs uppercase tracking-wider text-muted font-semibold">
              Benchmark Question Results ({benchmarkRecords.length})
            </p>
            <span className="text-[11px] text-muted">
              Click any question row to inspect full ground truth, answer, citations, and contexts
            </span>
          </div>

          {benchmarkRecordsLoading && benchmarkRecords.length === 0 ? (
            <div className="py-8 flex items-center justify-center gap-2 text-xs text-muted">
              <RefreshCw className="w-4 h-4 animate-spin text-primary" /> Loading benchmark records…
            </div>
          ) : benchmarkRecords.length === 0 ? (
            <div className="p-4 rounded-xl bg-white/[0.02] border border-border text-xs text-muted text-center">
              No individual benchmark results recorded for this run.
            </div>
          ) : (
            <div className="max-h-[500px] overflow-y-auto space-y-2 pr-1">
              {benchmarkRecords.map((record) => {
                const getScore = (name) => record.metrics?.find((m) => (m.metric_name || m.name) === name);
                const faithfulness = getScore('faithfulness');
                const relevancy = getScore('answer_relevancy');
                const precision = getScore('context_precision');
                const recall = getScore('context_recall');
                const citations = getScore('citation_correctness');

                return (
                  <div
                    key={record.record_id}
                    onClick={() => {
                      setSelectedResult(record);
                      setShowResultModal(true);
                    }}
                    className="p-3.5 rounded-xl bg-white/[0.02] border border-border hover:border-primary/50 transition-all cursor-pointer space-y-2"
                  >
                    <div className="flex items-center justify-between">
                      <div className="flex items-center gap-2">
                        <span className="font-mono font-semibold text-xs text-white">{record.question_id}</span>
                        <span className="text-[10px] px-2 py-0.5 rounded-full bg-white/[0.06] text-muted">
                          {record.category}
                        </span>
                      </div>
                      <div className="flex items-center gap-2">
                        <span className="text-[10px] uppercase font-medium text-success flex items-center gap-1">
                          <CheckCircle className="w-3 h-3" /> {record.status || 'completed'}
                        </span>
                        <Eye className="w-3.5 h-3.5 text-primary" />
                      </div>
                    </div>

                    <p className="text-xs text-white font-medium">{record.question}</p>
                    <p className="text-xs text-secondary-text line-clamp-2">{record.answer}</p>

                    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[10px] pt-1 border-t border-border/40">
                      <span>
                        <span className="text-muted">Faithfulness: </span>
                        <span className={`font-mono ${getMetricColor(faithfulness?.score)}`}>
                          {formatMetric(faithfulness?.score)}
                        </span>
                      </span>
                      <span>
                        <span className="text-muted">Relevancy: </span>
                        <span className={`font-mono ${getMetricColor(relevancy?.score)}`}>
                          {formatMetric(relevancy?.score)}
                        </span>
                      </span>
                      <span>
                        <span className="text-muted">Precision: </span>
                        <span className={`font-mono ${getMetricColor(precision?.score)}`}>
                          {formatMetric(precision?.score)}
                        </span>
                      </span>
                      <span>
                        <span className="text-muted">Recall: </span>
                        <span className={`font-mono ${getMetricColor(recall?.score)}`}>
                          {formatMetric(recall?.score)}
                        </span>
                      </span>
                      <span>
                        <span className="text-muted">Citations: </span>
                        <span className={`font-mono ${getMetricColor(citations?.score)}`}>
                          {formatMetric(citations?.score)}
                        </span>
                      </span>
                      <span>
                        <span className="text-muted">Latency: </span>
                        <span className="font-mono text-primary">
                          {formatMetric(record.latency_ms, true)}
                        </span>
                      </span>
                      <span className="text-muted ml-auto uppercase text-[9px]">
                        Cache: {record.cache_status || 'BYPASSED'}
                      </span>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>

      {/* ── SECTION G & H: LIVE QUERY EVALUATION ── */}
      <div className="p-5 rounded-2xl bg-white/[0.04] border border-border space-y-5">
        <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 pb-3 border-b border-border">
          <div>
            <h2 className="text-sm font-semibold text-white uppercase tracking-wider flex items-center gap-2">
              <Activity className="w-4 h-4 text-primary" /> Live Query Evaluation
            </h2>
            <p className="text-xs text-muted">
              Real-time evaluation telemetry captured from Enterprise Chat queries
            </p>
          </div>
          <span className="text-xs text-muted">
            Total live queries recorded: {liveTotal}
          </span>
        </div>

        {liveError ? (
          <div className="p-4 rounded-xl bg-error/10 border border-error/30 flex items-center justify-between">
            <p className="text-xs text-error">Unable to load live evaluation: {liveError}</p>
            <button onClick={fetchLive} className="px-3 py-1.5 rounded-lg text-xs gradient-btn text-white">
              Retry Live Evaluation
            </button>
          </div>
        ) : liveResults.length === 0 ? (
          <div className="py-8 text-center text-xs text-muted space-y-2">
            <AlertCircle className="w-6 h-6 mx-auto text-muted/60" />
            <p className="font-medium text-white">No live evaluation records yet</p>
            <p className="text-[11px] max-w-md mx-auto">
              Real queries processed through Enterprise Chat will be evaluated asynchronously and reported here.
            </p>
          </div>
        ) : (
          <div className="space-y-5">
            {/* Most Recent Live Query Card */}
            {(() => {
              const latest = liveResults[0];
              const score = (name) => latest.metrics?.find((m) => (m.metric_name || m.name) === name);
              const metricLabel = (name) => {
                const m = score(name);
                if (!m || m.status === 'not_applicable') return 'N/A';
                if (m.status !== 'computed' || m.score === null) return 'N/A';
                return `${(m.score * 100).toFixed(1)}%`;
              };

              return (
                <div className="p-4 rounded-xl bg-white/[0.02] border border-border space-y-3">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-semibold text-white">Most Recent Live Query</span>
                    <span
                      className={`text-[10px] uppercase font-medium px-2 py-0.5 rounded-full ${
                        latest.status === 'completed'
                          ? 'bg-success/15 text-success'
                          : latest.status === 'failed'
                          ? 'bg-error/15 text-error'
                          : 'bg-glow/15 text-glow'
                      }`}
                    >
                      {latest.status}
                    </span>
                  </div>

                  <div>
                    <p className="text-[10px] uppercase tracking-wider text-muted font-medium mb-1">User Query</p>
                    <p className="text-xs text-white whitespace-pre-wrap">{latest.query}</p>
                  </div>

                  <div>
                    <p className="text-[10px] uppercase tracking-wider text-muted font-medium mb-1">Assistant Answer</p>
                    <p className="text-xs text-secondary-text whitespace-pre-wrap">{latest.answer}</p>
                  </div>

                  {latest.error && <p className="text-xs text-error font-medium">{latest.error}</p>}

                  {/* 6 Metric cards for latest live query */}
                  <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-2">
                    {[
                      { key: 'faithfulness', label: 'Faithfulness' },
                      { key: 'answer_relevancy', label: 'Answer Relevancy' },
                      { key: 'context_precision', label: 'Context Precision' },
                      { key: 'context_recall', label: 'Context Recall' },
                      { key: 'citation_correctness', label: 'Citation Correctness' },
                      { key: 'response_latency', label: 'Response Latency' },
                    ].map(({ key, label }) => {
                      const m = score(key);
                      const isLat = key === 'response_latency';
                      const val = isLat
                        ? (latest.response_latency_ms ?? latest.latency_ms) != null
                          ? formatMetric(latest.response_latency_ms ?? latest.latency_ms, true)
                          : 'N/A'
                        : metricLabel(key);

                      return (
                        <div key={key} className="p-2 rounded-lg bg-white/[0.01] border border-border">
                          <p className="text-[9px] uppercase text-muted truncate">{label}</p>
                          <p className={`text-xs font-semibold font-mono mt-1 ${isLat ? 'text-primary' : getMetricColor(m?.score)}`}>
                            {val}
                          </p>
                          {key === 'context_recall' && m?.status === 'not_applicable' && (
                            <p className="text-[9px] text-muted mt-0.5">Reference answer N/A</p>
                          )}
                        </div>
                      );
                    })}
                  </div>

                  {/* Live telemetry row */}
                  <div className="flex flex-wrap gap-x-4 gap-y-1 text-[10px] text-muted pt-1 border-t border-border/40">
                    <span>
                      Cache: {(latest.cache_status || 'UNKNOWN').toUpperCase()}
                      {latest.cache_similarity != null ? ` (${(latest.cache_similarity * 100).toFixed(1)}%)` : ''}
                    </span>
                    <span>
                      Retrieval: {(latest.retrieval_latency_ms ?? latest.timings?.retrieval_time)?.toFixed(0) ?? 'N/A'} ms
                    </span>
                    <span>
                      Generation: {(latest.generation_latency_ms ?? latest.timings?.generation_time)?.toFixed(0) ?? 'N/A'} ms
                    </span>
                    <span>
                      Total Latency: {(latest.response_latency_ms ?? latest.latency_ms)?.toFixed(0) ?? 'N/A'} ms
                    </span>
                    {latest.request_id && <span>Request ID: {latest.request_id}</span>}
                    {latest.timestamp && <span>{new Date(latest.timestamp).toLocaleString()}</span>}
                  </div>
                </div>
              );
            })()}

            {/* SECTION H: Recent Live Queries Table (up to 50) */}
            <div className="space-y-2">
              <p className="text-xs uppercase tracking-wider text-muted font-semibold">
                Recent Queries (up to 50)
              </p>
              <div className="overflow-x-auto rounded-xl border border-border">
                <table className="w-full text-left text-[11px]">
                  <thead className="bg-white/[0.03] text-muted border-b border-border">
                    <tr>
                      <th className="py-2.5 px-3">Query</th>
                      <th className="py-2.5 px-3">Faithfulness</th>
                      <th className="py-2.5 px-3">Relevancy</th>
                      <th className="py-2.5 px-3">Precision</th>
                      <th className="py-2.5 px-3">Recall</th>
                      <th className="py-2.5 px-3">Citation</th>
                      <th className="py-2.5 px-3">Latency</th>
                      <th className="py-2.5 px-3">Status</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/60">
                    {liveResults.slice(0, 50).map((record) => {
                      const getScore = (name) => {
                        const m = record.metrics?.find((item) => (item.metric_name || item.name) === name);
                        if (!m || m.status === 'not_applicable' || m.score === null) return 'N/A';
                        return `${(m.score * 100).toFixed(0)}%`;
                      };

                      return (
                        <tr key={record.record_id} className="hover:bg-white/[0.02]">
                          <td className="py-2 px-3 text-white max-w-[260px] truncate" title={record.query}>
                            {record.query}
                          </td>
                          <td className="py-2 px-3 text-secondary-text font-mono">{getScore('faithfulness')}</td>
                          <td className="py-2 px-3 text-secondary-text font-mono">{getScore('answer_relevancy')}</td>
                          <td className="py-2 px-3 text-secondary-text font-mono">{getScore('context_precision')}</td>
                          <td className="py-2 px-3 text-muted font-mono">{getScore('context_recall')}</td>
                          <td className="py-2 px-3 text-secondary-text font-mono">{getScore('citation_correctness')}</td>
                          <td className="py-2 px-3 text-muted font-mono">
                            {(record.response_latency_ms ?? record.latency_ms)?.toFixed(0) ?? 'N/A'} ms
                          </td>
                          <td className="py-2 px-3 text-muted">{record.status}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        )}
      </div>

      {/* ── RESULT INSPECTION MODAL ── */}
      {showResultModal && selectedResult && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 backdrop-blur-sm p-4 sm:p-6">
          <div className="glass-card p-6 w-full max-w-4xl max-h-[85vh] overflow-y-auto space-y-4 rounded-2xl border border-border">
            <div className="flex items-center justify-between pb-3 border-b border-border">
              <div>
                <p className="text-sm font-semibold text-white flex items-center gap-2">
                  <Eye className="w-4 h-4 text-primary" />
                  Benchmark Result Inspection: {selectedResult.question_id || selectedResult.record_id}
                </p>
                <p className="text-xs text-muted">Category: {selectedResult.category}</p>
              </div>
              <button
                onClick={() => setShowResultModal(false)}
                className="p-1.5 rounded-lg text-muted bg-white/[0.04] border border-border hover:text-white"
              >
                <XCircle className="w-4 h-4" />
              </button>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <div className="p-3.5 rounded-xl bg-white/[0.02] border border-border space-y-1">
                <p className="text-[10px] uppercase tracking-wider text-muted font-semibold">Test Question</p>
                <p className="text-xs text-white whitespace-pre-wrap">{selectedResult.question}</p>
              </div>

              <div className="p-3.5 rounded-xl bg-white/[0.02] border border-border space-y-1">
                <p className="text-[10px] uppercase tracking-wider text-muted font-semibold">Reference Ground Truth</p>
                <p className="text-xs text-secondary-text whitespace-pre-wrap">
                  {selectedResult.ground_truth || 'None'}
                </p>
              </div>
            </div>

            <div className="p-3.5 rounded-xl bg-white/[0.02] border border-border space-y-1">
              <p className="text-[10px] uppercase tracking-wider text-muted font-semibold">RAG Generated Answer</p>
              <p className="text-xs text-white whitespace-pre-wrap">{selectedResult.answer}</p>
            </div>

            {/* Metrics Breakdown */}
            <div className="p-3.5 rounded-xl bg-white/[0.02] border border-border space-y-2">
              <p className="text-[10px] uppercase tracking-wider text-muted font-semibold">Evaluation Metrics</p>
              <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
                {selectedResult.metrics?.map((metric) => (
                  <div key={metric.metric_name || metric.name} className="p-2 rounded-lg bg-white/[0.02] border border-border">
                    <p className="text-[9px] uppercase text-muted">{metric.metric_name || metric.name}</p>
                    <p className={`text-xs font-semibold font-mono mt-0.5 ${getMetricColor(metric.score)}`}>
                      {metric.score !== null ? `${(metric.score * 100).toFixed(1)}%` : 'N/A'}
                    </p>
                    {metric.explanation && (
                      <p className="text-[9px] text-muted mt-1 line-clamp-2" title={metric.explanation}>
                        {metric.explanation}
                      </p>
                    )}
                  </div>
                ))}
              </div>
            </div>

            {/* Retrieved Contexts */}
            <div className="p-3.5 rounded-xl bg-white/[0.02] border border-border space-y-2">
              <p className="text-[10px] uppercase tracking-wider text-muted font-semibold">
                Retrieved Contexts ({selectedResult.contexts?.length || 0})
              </p>
              <div className="max-h-[160px] overflow-y-auto space-y-1.5 pr-1">
                {selectedResult.contexts?.map((ctx, idx) => (
                  <div key={idx} className="p-2 rounded bg-white/[0.01] border border-border/40 text-[11px] text-secondary-text">
                    {ctx}
                  </div>
                ))}
              </div>
            </div>

            {/* Expected Sources & Citations */}
            <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
              <div className="p-3 rounded-xl bg-white/[0.02] border border-border">
                <p className="text-[10px] uppercase tracking-wider text-muted font-semibold mb-1.5">Expected Sources</p>
                <div className="flex flex-wrap gap-1.5">
                  {selectedResult.expected_sources?.map((s, idx) => (
                    <span key={idx} className="text-[10px] px-2 py-0.5 rounded-full bg-primary/15 text-glow font-mono">
                      {s}
                    </span>
                  ))}
                </div>
              </div>

              <div className="p-3 rounded-xl bg-white/[0.02] border border-border">
                <p className="text-[10px] uppercase tracking-wider text-muted font-semibold mb-1.5">Actual Citations</p>
                <div className="flex flex-wrap gap-1.5">
                  {selectedResult.citations?.length ? (
                    selectedResult.citations.map((c, idx) => (
                      <span key={idx} className="text-[10px] px-2 py-0.5 rounded-full bg-success/15 text-success font-mono">
                        {typeof c === 'string' ? c : JSON.stringify(c)}
                      </span>
                    ))
                  ) : (
                    <span className="text-xs text-muted">None</span>
                  )}
                </div>
              </div>
            </div>

            <div className="flex items-center justify-between text-xs text-muted pt-2 border-t border-border">
              <span>Latency: {selectedResult.latency_ms?.toFixed(0)} ms</span>
              <span>Cache: {(selectedResult.cache_status || 'BYPASSED').toUpperCase()}</span>
              <span>Timestamp: {selectedResult.timestamp ? new Date(selectedResult.timestamp).toLocaleString() : 'N/A'}</span>
            </div>
          </div>
        </div>
      )}
    </div>
  );
};

const Admin = () => {
  const [activeTab, setActiveTab] = useState('overview');
  const [stats, setStats] = useState(null);
  const [audit, setAudit] = useState([]);
  const [agentEvents, setAgentEvents] = useState([]);
  const [emailLog, setEmailLog] = useState([]);
  const [evaluationKey, setEvaluationKey] = useState(0);

  const refreshStats = useCallback(async () => {
    try {
      setStats(await adminStats());
    } catch (error) {
      toast.error(error.message);
    }
  }, []);

  const fetchAudit = useCallback(async () => {
    try {
      setAudit(await adminAudit());
    } catch (error) {
      toast.error(error.message);
    }
  }, []);

  const fetchAgentEvents = useCallback(async () => {
    try {
      setAgentEvents(await adminAgentEvents());
    } catch (error) {
      toast.error(error.message);
    }
  }, []);

  const fetchEmailLog = useCallback(async () => {
    try {
      setEmailLog(await adminEmailLog());
    } catch (error) {
      toast.error(error.message);
    }
  }, []);

  useEffect(() => {
    refreshStats();
  }, [refreshStats]);

  useEffect(() => {
    if (activeTab === 'audit') fetchAudit();
    if (activeTab === 'agent') fetchAgentEvents();
    if (activeTab === 'email') fetchEmailLog();
    if (activeTab === 'evaluation') setEvaluationKey(prev => prev + 1);
  }, [activeTab, fetchAudit, fetchAgentEvents, fetchEmailLog]);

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
      <div className="px-6 py-4 glass-card rounded-none border-x-0 border-t-0 flex items-center justify-between">
        <div>
          <h1 className="text-lg font-semibold text-white">Admin</h1>
          <p className="text-[11px] text-muted">Platform administration, governance and observability</p>
        </div>
        <button
          onClick={refreshStats}
          className="p-2 rounded-lg text-muted bg-white/[0.04] border border-border hover:text-white"
          title="Refresh"
        >
          <RefreshCw className="w-4 h-4" />
        </button>
      </div>

      <div className="flex-1 min-h-0 overflow-y-auto p-6">
        <Tabs active={activeTab} onChange={setActiveTab} />
        {activeTab === 'overview' && <OverviewTab stats={stats} onPurge={handlePurge} />}
        {activeTab === 'users' && <UsersTab onChanged={refreshStats} />}
        {activeTab === 'workspaces' && <WorkspacesTab onChanged={refreshStats} />}
        {activeTab === 'connectors' && <ConnectorsTab />}
        {activeTab === 'audit' && <LogTable rows={audit} columns={auditColumns} render={(row, column) => <span className={column.class}>{row[column.key] ?? '—'}</span>} />}
        {activeTab === 'agent' && (
          <LogTable
            rows={agentEvents}
            columns={agentColumns}
            render={(row, column) =>
              column.key === 'risk_level' ? (
                <span
                  className={`px-2 py-0.5 rounded-full capitalize ${
                    row.risk_level === 'high'
                      ? 'bg-error/15 text-error'
                      : row.risk_level === 'medium'
                        ? 'bg-glow/15 text-glow'
                        : 'bg-success/15 text-success'
                  }`}
                >
                  {row.risk_level || 'low'}
                </span>
              ) : (
                <span className={column.class}>{row[column.key] ?? '—'}</span>
              )
            }
          />
        )}
        {activeTab === 'email' && (
          <LogTable
            rows={emailLog}
            columns={emailColumns}
            render={(row, column) =>
              column.key === 'status' ? (
                <span
                  className={`px-2 py-0.5 rounded-full capitalize ${
                    row.status === 'sent' ? 'bg-success/15 text-success' : 'bg-error/15 text-error'
                  }`}
                >
                  {row.status || 'unknown'}
                </span>
              ) : (
                <span className={column.class}>
                  {column.key === 'recipients' ? (row.recipients || []).join(', ') : row[column.key] ?? '—'}
                </span>
              )
            }
          />
        )}
        {activeTab === 'evaluation' && <EvaluationTab key={evaluationKey} />}
      </div>
    </div>
  );
};

export default Admin;
