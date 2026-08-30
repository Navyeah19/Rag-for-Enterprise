import { useState, useEffect, useCallback } from 'react';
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
} from 'lucide-react';
import { useAuth } from '../context/AuthContext';
import {
  adminStats,
  adminAudit,
  adminAgentEvents,
  adminEmailLog,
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
    <p className="text-2xl font-semibold text-white">{value ?? '—'}</p>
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
              <option key={role} value={role} className="bg-[#0B0615]">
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
                <option value="" className="bg-[#0B0615]">Add member...</option>
                {users
                  .filter((u) => !(members[workspace.name] || []).some((m) => m.user_id === u.id))
                  .map((u) => (
                    <option key={u.id} value={u.id} className="bg-[#0B0615]">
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
            <option value="local_folder" className="bg-[#0B0615]">local_folder</option>
            <option value="git" className="bg-[#0B0615]">git</option>
          </select>
          <select
            value={form.workspace}
            onChange={(e) => setForm({ ...form, workspace: e.target.value })}
            className="glass-input rounded-xl px-3 py-2 text-xs text-white focus:outline-none"
          >
            {workspaces.map((ws) => (
              <option key={ws.name} value={ws.name} className="bg-[#0B0615]">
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

const Admin = () => {
  const [activeTab, setActiveTab] = useState('overview');
  const [stats, setStats] = useState(null);
  const [audit, setAudit] = useState([]);
  const [agentEvents, setAgentEvents] = useState([]);
  const [emailLog, setEmailLog] = useState([]);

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
      </div>
    </div>
  );
};

export default Admin;
