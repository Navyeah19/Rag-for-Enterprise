import axios from 'axios';

export const API_URL = import.meta.env.VITE_API_URL;

export const TOKEN_KEY = 'querya.access_token';
export const REFRESH_KEY = 'querya.refresh_token';

export const getAccessToken = () => localStorage.getItem(TOKEN_KEY);
export const getRefreshToken = () => localStorage.getItem(REFRESH_KEY);

const setAuthTokens = ({ access_token, refresh_token }) => {
  if (access_token) localStorage.setItem(TOKEN_KEY, access_token);
  if (refresh_token) localStorage.setItem(REFRESH_KEY, refresh_token);
};

export const clearAuthTokens = () => {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(REFRESH_KEY);
};

const api = axios.create({
  baseURL: API_URL,
  timeout: 600000,
  headers: {
    'Content-Type': 'application/json',
  },
});

api.interceptors.request.use(
  (config) => {
    const token = getAccessToken();
    if (token) {
      config.headers = config.headers || {};
      config.headers.Authorization = `Bearer ${token}`;
    }
    return config;
  },
  (error) => Promise.reject(error)
);

let refreshingPromise = null;

const refreshAccessToken = async () => {
  const refreshToken = getRefreshToken();
  if (!refreshToken) throw new Error('No refresh token');
  const { data } = await axios.post(`${API_URL}/auth/refresh`, { refresh_token: refreshToken });
  setAuthTokens(data);
  return data.access_token;
};

api.interceptors.response.use(
  (response) => response,
  async (error) => {
    const original = error.config;
    if (error.response?.status === 401 && original && !original._retried) {
      original._retried = true;
      try {
        refreshingPromise = refreshingPromise || refreshAccessToken();
        const token = await refreshingPromise;
        refreshingPromise = null;
        original.headers = original.headers || {};
        original.headers.Authorization = `Bearer ${token}`;
        return api(original);
      } catch (refreshError) {
        refreshingPromise = null;
        clearAuthTokens();
        window.dispatchEvent(new CustomEvent('querya:unauthorized'));
        return Promise.reject(refreshError);
      }
    }
    const message =
      error.response?.data?.detail ||
      error.response?.data?.message ||
      error.message ||
      'Network error occurred';
    return Promise.reject(new Error(typeof message === 'string' ? message : JSON.stringify(message)));
  }
);

// ── Authentication ──────────────────────────────────────────────────────────

export const login = async (email, password) => {
  const { data } = await axios.post(`${API_URL}/auth/login`, { email, password });
  setAuthTokens(data);
  return data;
};

export const logout = async () => {
  try {
    await api.post('/auth/logout');
  } finally {
    clearAuthTokens();
  }
};

export const getMe = async () => {
  const { data } = await api.get('/auth/me');
  return data;
};

export const changePassword = async (currentPassword, newPassword) => {
  const { data } = await api.post('/auth/change-password', {
    current_password: currentPassword,
    new_password: newPassword,
  });
  return data;
};

// ── Workspace conversations ─────────────────────────────────────────────────

export const createConversation = async (workspace = 'enterprise', title) => {
  const { data } = await api.post('/workspace/conversations', { workspace, title });
  return data;
};

export const getConversations = async (workspace, limit = 100) => {
  const { data } = await api.get('/workspace/conversations', { params: { workspace, limit } });
  return data;
};

export const getConversation = async (conversationId) => {
  const { data } = await api.get(`/workspace/conversations/${conversationId}`);
  return data;
};

export const searchConversations = async (q, workspace) => {
  const { data } = await api.get('/workspace/conversations/search', { params: { q, workspace } });
  return data;
};

export const renameConversation = async (conversationId, title) => {
  const { data } = await api.patch(`/workspace/conversations/${conversationId}`, { title });
  return data;
};

export const deleteConversation = async (conversationId) => {
  const { data } = await api.delete(`/workspace/conversations/${conversationId}`);
  return data;
};

// ── Workspace chat (persistent, memory-aware, workspace-isolated) ───────────

export const sendWorkspaceMessage = async (conversationId, question, workspace) => {
  const { data } = await api.post(`/workspace/conversations/${conversationId}/messages`, {
    question,
    workspace,
  });
  return data;
};

// ── Conversation file attachments ───────────────────────────────────────────

export const getConversationFiles = async (conversationId) => {
  const { data } = await api.get(`/workspace/conversations/${conversationId}/files`);
  return data;
};

export const uploadConversationFile = async (conversationId, file, onProgress) => {
  const formData = new FormData();
  formData.append('file', file);
  const { data } = await api.post(`/workspace/conversations/${conversationId}/files`, formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    onUploadProgress: (event) => {
      if (onProgress && event.total) {
        onProgress(Math.round((event.loaded * 100) / event.total));
      }
    },
  });
  return data;
};

export const reindexConversationFiles = async (conversationId) => {
  const { data } = await api.post(`/workspace/conversations/${conversationId}/files/reindex`);
  return data;
};

export const deleteConversationFile = async (conversationId, filename) => {
  const { data } = await api.delete(
    `/workspace/conversations/${conversationId}/files/${encodeURIComponent(filename)}`
  );
  return data;
};

export const reindexConversationFile = async (conversationId, filename) => {
  const { data } = await api.post(
    `/workspace/conversations/${conversationId}/files/${encodeURIComponent(filename)}/reindex`
  );
  return data;
};

export const clearConversationFiles = async (conversationId) => {
  const { data } = await api.delete(`/workspace/conversations/${conversationId}/files`);
  return data;
};

// ── Long-term memory ────────────────────────────────────────────────────────

export const searchMemory = async (q, topK) => {
  const { data } = await api.get('/workspace/memory/search', { params: { q, top_k: topK } });
  return data;
};

export const recentMemory = async (limit = 10) => {
  const { data } = await api.get('/workspace/memory/recent', { params: { limit } });
  return data;
};

// ── Knowledge base management ───────────────────────────────────────────────

export const kbListDocuments = async () => {
  const { data } = await api.get('/workspace/kb/documents');
  return data;
};

export const kbGetStats = async () => {
  const { data } = await api.get('/workspace/kb/stats');
  return data;
};

export const kbIndexAll = async () => {
  const { data } = await api.post('/workspace/kb/index');
  return data;
};

export const kbAddDocument = async (file, onProgress) => {
  const formData = new FormData();
  formData.append('file', file);
  const { data } = await api.post('/workspace/kb/documents', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    onUploadProgress: (event) => {
      if (onProgress && event.total) {
        onProgress(Math.round((event.loaded * 100) / event.total));
      }
    },
  });
  return data;
};

export const kbReplaceDocument = async (file) => {
  const formData = new FormData();
  formData.append('file', file);
  const { data } = await api.post('/workspace/kb/documents/replace', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
  });
  return data;
};

export const kbRemoveDocument = async (filename) => {
  const { data } = await api.delete(`/workspace/kb/documents/${encodeURIComponent(filename)}`);
  return data;
};

export const kbReindexDocument = async (filename) => {
  const { data } = await api.post(
    `/workspace/kb/documents/${encodeURIComponent(filename)}/reindex`
  );
  return data;
};

export const kbGetSyncStatus = async () => {
  const { data } = await api.get('/workspace/kb/sync-status');
  return data;
};

export const kbRunSync = async () => {
  const { data } = await api.post('/workspace/kb/sync');
  return data;
};

export const kbFileUrl = (filename) => {
  const token = getAccessToken();
  const base = `${API_URL}/workspace/kb/file/${encodeURIComponent(filename)}`;
  return token ? `${base}?token=${encodeURIComponent(token)}` : base;
};

export const getDocumentPreview = async (previewUrl) => {
  const { data } = await api.get(previewUrl);
  return data;
};

export const fetchAuthenticatedBlob = async (fileUrl) => {
  const response = await api.get(fileUrl, { responseType: 'blob' });
  return URL.createObjectURL(response.data);
};

// ── Health ──────────────────────────────────────────────────────────────────

export const checkHealth = async () => {
  const { data } = await api.get('/health');
  return data;
};

// ── Workspace registry ──────────────────────────────────────────────────────

export const listWorkspaces = async () => {
  const { data } = await api.get('/workspace/workspaces');
  return data;
};

export const createWorkspace = async (payload) => {
  const { data } = await api.post('/workspace/workspaces', payload);
  return data;
};

export const updateWorkspace = async (name, payload) => {
  const { data } = await api.patch(`/workspace/workspaces/${encodeURIComponent(name)}`, payload);
  return data;
};

export const deleteWorkspace = async (name) => {
  const { data } = await api.delete(`/workspace/workspaces/${encodeURIComponent(name)}`);
  return data;
};

export const listWorkspaceMembers = async (name) => {
  const { data } = await api.get(`/workspace/workspaces/${encodeURIComponent(name)}/members`);
  return data;
};

export const addWorkspaceMember = async (name, user_id, role) => {
  const { data } = await api.post(`/workspace/workspaces/${encodeURIComponent(name)}/members`, {
    user_id,
    role,
  });
  return data;
};

export const removeWorkspaceMember = async (name, user_id) => {
  const { data } = await api.delete(
    `/workspace/workspaces/${encodeURIComponent(name)}/members/${encodeURIComponent(user_id)}`
  );
  return data;
};

// ── Long-term memory panel ──────────────────────────────────────────────────

export const getRecentMemory = async (limit = 10) => {
  const { data } = await api.get('/workspace/memory/recent', { params: { limit } });
  return data;
};

// ── KB health + version history ─────────────────────────────────────────────

export const kbGetHealth = async () => {
  const { data } = await api.get('/workspace/kb/health');
  return data;
};

export const kbGetVersions = async () => {
  const { data } = await api.get('/workspace/kb/versions');
  return data;
};

// ── Connectors ──────────────────────────────────────────────────────────────

export const listConnectors = async () => {
  const { data } = await api.get('/connectors');
  return data;
};

export const createConnector = async (payload) => {
  const { data } = await api.post('/connectors', payload);
  return data;
};

export const updateConnector = async (connectorId, payload) => {
  const { data } = await api.patch(`/connectors/${connectorId}`, payload);
  return data;
};

export const deleteConnector = async (connectorId) => {
  const { data } = await api.delete(`/connectors/${connectorId}`);
  return data;
};

export const runConnector = async (connectorId) => {
  const { data } = await api.post(`/connectors/${connectorId}/run`);
  return data;
};

export const searchConnector = async (connectorId, question) => {
  const { data } = await api.post(`/connectors/${connectorId}/search`, { question });
  return data;
};

// ── Admin: user management ──────────────────────────────────────────────────

export const listUsers = async () => {
  const { data } = await api.get('/auth/users');
  return data;
};

export const createUser = async (payload) => {
  const { data } = await api.post('/auth/users', payload);
  return data;
};

export const updateUser = async (userId, payload) => {
  const { data } = await api.patch(`/auth/users/${userId}`, payload);
  return data;
};

export const deleteUser = async (userId) => {
  const { data } = await api.delete(`/auth/users/${userId}`);
  return data;
};

export const resetUserPassword = async (userId, newPassword) => {
  const { data } = await api.post(`/auth/users/${userId}/reset-password`, {
    new_password: newPassword,
  });
  return data;
};

// ── Admin: platform analytics ───────────────────────────────────────────────

export const adminStats = async () => {
  const { data } = await api.get('/admin/stats');
  return data;
};

export const adminAudit = async (limit = 100) => {
  const { data } = await api.get('/admin/audit', { params: { limit } });
  return data;
};

export const adminAgentEvents = async (limit = 100) => {
  const { data } = await api.get('/admin/agent-events', { params: { limit } });
  return data;
};

export const adminEmailLog = async (limit = 100) => {
  const { data } = await api.get('/admin/email-log', { params: { limit } });
  return data;
};

export const purgeExpiredSessions = async () => {
  const { data } = await api.delete('/admin/sessions/expired');
  return data;
};

// ── Email log (manager+) ────────────────────────────────────────────────────

export const getEmailLog = async (limit = 100) => {
  const { data } = await api.get('/email/log', { params: { limit } });
  return data;
};

export default api;
