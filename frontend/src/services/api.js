import axios from 'axios';

export const API_URL = import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000';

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

export const LOGIN_TIMEOUT_MS = 10000;

export const login = async (email, password) => {
  try {
    const { data } = await axios.post(
      `${API_URL}/auth/login`,
      { email, password },
      { timeout: LOGIN_TIMEOUT_MS }
    );
    setAuthTokens(data);
    return data;
  } catch (error) {
    if (error.code === 'ECONNABORTED' || error.message?.includes('timeout') || error.message?.includes('timed out')) {
      throw new Error('Login request timed out. Please check backend connection.');
    }
    const message =
      error.response?.data?.detail ||
      error.response?.data?.message ||
      (error.response ? 'Invalid email or password' : 'Unable to reach backend server. Please verify backend is running.');
    throw new Error(typeof message === 'string' ? message : JSON.stringify(message));
  }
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

export const streamKnowledgeChat = async (question, metadataFilter = null, onChunk, onError, onDone, conversationId = null, signal = null) => {
  const token = getAccessToken();
  const headers = {
    'Content-Type': 'application/json',
  };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }

  try {
    const response = await fetch(`${API_URL}/knowledge/chat/stream`, {
      method: 'POST',
      headers,
      body: JSON.stringify({
        question,
        metadata_filter: metadataFilter,
        conversation_id: conversationId,
      }),
      signal,
    });

    if (!response.ok) {
      throw new Error(`HTTP error! status: ${response.status}`);
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;

      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = lines.pop(); // Keep incomplete line in buffer

      for (const line of lines) {
        if (line.trim()) {
          try {
            const data = JSON.parse(line);
            if (data.type === 'chunk' && onChunk) {
              onChunk(data.content);
            } else if (data.type === 'metadata' && onChunk) {
              onChunk(null, data); // Metadata as second parameter
            } else if (data.type === 'done' && onDone) {
              onDone(data);
            } else if (data.type === 'error' && onError) {
              onError(new Error(data.error));
            } else if (data.type === 'cache_hit' && onDone) {
              onDone(data);
            } else if (data.type === 'complete' && onDone) {
              onDone(data);
            }
          } catch (e) {
            console.error('Error parsing stream line:', e, line);
          }
        }
      }
    }
  } catch (error) {
    if (error.name === 'AbortError') {
      // Stream was aborted, don't call onError - the abort is intentional
      return;
    }
    if (onError) onError(error);
  }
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

export const kbStartIndexJob = async () => {
  const { data } = await api.post('/workspace/kb/index/jobs');
  return data;
};

export const kbGetIndexJob = async () => {
  const { data } = await api.get('/workspace/kb/index/job');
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

export const fetchCombinedEvidencePdf = async ({
  citations = [],
  question = '',
  answerTitle = '',
  workspace = 'enterprise',
  conversationId = null,
}) => {
  const url = workspace === 'upload' && conversationId
    ? '/workspace/evidence-pdf'
    : '/knowledge/evidence-pdf';

  const response = await api.post(
    url,
    {
      citations,
      question,
      answer_title: answerTitle,
      workspace,
      conversation_id: conversationId,
    },
    { responseType: 'blob' }
  );

  const indexHeader = response.headers?.['x-evidence-index'] || response.headers?.get?.('x-evidence-index');
  let mapping = [];
  if (indexHeader) {
    try {
      mapping = typeof indexHeader === 'string' ? JSON.parse(indexHeader) : indexHeader;
    } catch {
      mapping = [];
    }
  }

  const blobUrl = URL.createObjectURL(response.data);
  return { blobUrl, mapping, blob: response.data };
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

// ── Admin: evaluation ────────────────────────────────────────────────────────

export const adminEvaluationSummary = async (runId = null) => {
  const { data } = await api.get('/admin/evaluation/summary', {
    params: runId ? { run_id: runId } : {},
  });
  return data;
};

export const adminEvaluationMetrics = async (runId = null) => {
  const { data } = await api.get('/admin/evaluation/metrics', {
    params: runId ? { run_id: runId } : {},
  });
  return data;
};

export const adminEvaluationResults = async (limit = 500, params = {}) => {
  const { data } = await api.get('/admin/evaluation/results', {
    params: { limit, ...params },
  });
  return data;
};

export const adminStartBenchmark = async () => {
  const { data } = await api.post('/admin/evaluation/benchmark/start');
  return data;
};

export const adminBenchmarkStatus = async (runId) => {
  const { data } = await api.get(`/admin/evaluation/benchmark/status/${runId}`);
  return data;
};

export const adminBenchmarkRuns = async () => {
  const { data } = await api.get('/admin/evaluation/benchmark/runs');
  return data;
};

export const adminBenchmarkResult = async (recordId) => {
  const { data } = await api.get(`/admin/evaluation/benchmark/result/${recordId}`);
  return data;
};

export const adminBenchmarkRunRecords = async (runId) => {
  const { data } = await api.get(`/admin/evaluation/benchmark/run/${runId}/records`);
  return data;
};

export const getEvaluationDataset = async () => {
  try {
    const datasetModule = await import('../data/evaluation_dataset.json');
    return datasetModule.default || datasetModule;
  } catch (err) {
    console.error('Failed to load evaluation dataset:', err);
    throw new Error('Unable to load evaluation dataset: ' + (err.message || String(err)));
  }
};

// ── Email Agent & Delivery (Gmail SMTP) ───────────────────────────────────

export const getEmailConfigStatus = async () => {
  const { data } = await api.get('/email/config-status');
  return data;
};

export const generateEmailDraft = async (payload) => {
  const { data } = await api.post('/email/generate-draft', payload);
  return data;
};

export const sendEmail = async (payload) => {
  const { data } = await api.post('/email/send', payload);
  return data;
};

export const sendAgentEmail = async (payload) => {
  const { data } = await api.post('/email/agent-send', payload);
  return data;
};

export const getEmailLog = async (limit = 100) => {
  const { data } = await api.get('/email/log', { params: { limit } });
  return data;
};

// ── Change Impact & Risk Analyzer ─────────────────────────────────────────

export const analyzeChangeImpact = async (payload) => {
  const { data } = await api.post('/impact/analyze', payload);
  return data;
};

export const compareChangeScenarios = async (payload) => {
  const { data } = await api.post('/impact/compare', payload);
  return data;
};

export default api;

