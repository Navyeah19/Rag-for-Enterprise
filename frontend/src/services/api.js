import axios from 'axios';

export const API_URL = import.meta.env.VITE_API_URL || 'http://127.0.0.1:8000';

// Session credentials live in HttpOnly cookies set by the backend. The access
// token is additionally held in memory only — never localStorage,
// sessionStorage, or a JS-readable cookie — so API calls can travel as
// Authorization: Bearer while direct file URLs keep using cookies. Only the
// non-sensitive CSRF cookie is read to mirror it into the X-CSRF-Token header.
const CSRF_COOKIE = 'querya_csrf';
const SAFE_METHODS = new Set(['GET', 'HEAD', 'OPTIONS', 'TRACE']);

let accessToken = null;

export const setAccessToken = (token) => {
  accessToken = typeof token === 'string' && token.trim() ? token : null;
};

export const clearAccessToken = () => {
  accessToken = null;
};

export const getAccessToken = () => accessToken;

const readCookie = (name) => {
  if (typeof document === 'undefined') return null;
  const pattern = new RegExp(`(?:^|; )${name.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}=([^;]*)`);
  const match = document.cookie.match(pattern);
  return match ? decodeURIComponent(match[1]) : null;
};

const csrfHeaders = () => {
  const token = readCookie(CSRF_COOKIE);
  return token ? { 'X-CSRF-Token': token } : {};
};

const api = axios.create({
  baseURL: API_URL,
  timeout: 600000,
  withCredentials: true,
  headers: {
    'Content-Type': 'application/json',
  },
});

api.interceptors.request.use(
  (config) => {
    config.headers = config.headers || {};
    if (accessToken && !config._skipAuthHeader) {
      config.headers.Authorization = `Bearer ${accessToken}`;
    }
    if (!SAFE_METHODS.has((config.method || 'get').toUpperCase())) {
      const csrf = readCookie(CSRF_COOKIE);
      if (csrf) config.headers['X-CSRF-Token'] = csrf;
    }
    return config;
  },
  (error) => Promise.reject(error)
);

let refreshingPromise = null;

const refreshAccessToken = async () => {
  // The refresh token travels only in the HttpOnly cookie. This request goes
  // through the same instance (and request interceptor) as every other unsafe
  // call, so X-CSRF-Token is attached to the real refresh request rather than
  // being supplied ad hoc at one call site. `_skipAuthRefresh` prevents a 401
  // from this request from recursively triggering another refresh, and
  // `_skipAuthHeader` keeps a stale access token from riding along.
  const { data } = await api.post('/auth/refresh', undefined, {
    withCredentials: true,
    _skipAuthRefresh: true,
    _skipAuthHeader: true,
  });
  setAccessToken(data?.access_token);
  return data.access_token;
};

api.interceptors.response.use(
  (response) => response,
  async (error) => {
    const original = error.config;
    if (
      error.response?.status === 401 &&
      original &&
      !original._retried &&
      !original._skipAuthRefresh
    ) {
      original._retried = true;
      try {
        refreshingPromise = refreshingPromise || refreshAccessToken();
        await refreshingPromise;
        refreshingPromise = null;
        return api(original);
      } catch (refreshError) {
        refreshingPromise = null;
        clearAccessToken();
        window.dispatchEvent(new CustomEvent('querya:unauthorized'));
        return Promise.reject(refreshError);
      }
    }
    if (error.response?.status === 401) {
      // Any 401 reaching this point is terminal: it was not retried with a
      // freshly issued token, so the in-memory credential is no longer usable.
      clearAccessToken();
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
      { timeout: LOGIN_TIMEOUT_MS, withCredentials: true }
    );
    setAccessToken(data?.access_token);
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
    // Clear locally even when the request fails: the user asked to sign out.
    clearAccessToken();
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

export const streamKnowledgeChat = async (question, metadataFilter = null, onChunk, onError, onDone, conversationId = null, signal = null, forceProvider = null) => {
  const headers = {
    'Content-Type': 'application/json',
    ...csrfHeaders(),
    // Native fetch cannot use the Axios interceptor, so the in-memory token is
    // attached here explicitly. Cookies remain enabled for the same request.
    ...(accessToken ? { Authorization: `Bearer ${accessToken}` } : {}),
  };

  try {
    const response = await fetch(`${API_URL}/knowledge/chat/stream`, {
      method: 'POST',
      headers,
      credentials: 'include',
      body: JSON.stringify({
        question,
        metadata_filter: metadataFilter,
        conversation_id: conversationId,
        ...(forceProvider ? { force_provider: forceProvider } : {}),
      }),
      signal,
    });

    if (!response.ok) {
      throw new Error(`HTTP error! status: ${response.status}`);
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    let completionReceived = false;

    const handleStreamLine = (line) => {
      if (!line.trim()) return;
      try {
        const data = JSON.parse(line);
        if (data.type === 'chunk' && onChunk) {
          onChunk(data.content);
        } else if (data.type === 'metadata' && onChunk) {
          onChunk(null, data);
        } else if (data.type === 'done' && onDone) {
          completionReceived = true;
          onDone(data);
        } else if (data.type === 'error' && onError) {
          completionReceived = true;
          // The backend classifies provider failures, so the message is already
          // user-facing. Keep the code/retryable flags for the retry affordance.
          const error = new Error(data.error || 'The AI response service is temporarily unavailable. Please try again shortly.');
          error.code = data.code;
          error.retryable = Boolean(data.retryable);
          error.fallbackUsed = Boolean(data.fallback_used);
          error.providerOffline = Boolean(data.provider_offline);
          onError(error);
        } else if (data.type === 'cache_hit' && onDone) {
          completionReceived = true;
          onDone(data);
        } else if (data.type === 'complete' && onDone) {
          completionReceived = true;
          onDone(data);
        }
      } catch (e) {
        console.error('Error parsing stream line:', e, line);
      }
    };

    while (true) {
      const { done, value } = await reader.read();
      if (done) {
        buffer += decoder.decode();
        if (buffer.trim()) handleStreamLine(buffer);
        break;
      }

      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split('\n');
      buffer = lines.pop(); // Keep incomplete line in buffer

      for (const line of lines) {
        handleStreamLine(line);
      }
    }
    if (!completionReceived && onError) {
      onError(new Error('The response stream ended before completion.'));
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

export const uploadConversationFiles = async (conversationId, files, onProgress) => {
  const formData = new FormData();
  files.forEach((file) => formData.append('files', file));
  const { data } = await api.post(`/workspace/conversations/${conversationId}/files/batch`, formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    onUploadProgress: (event) => {
      if (onProgress && event.total) onProgress(Math.round((event.loaded * 100) / event.total));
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

export const getConversationFileChunks = async (conversationId, filename, limit = 100) => {
  const { data } = await api.get(
    `/workspace/conversations/${conversationId}/files/${encodeURIComponent(filename)}/chunks`,
    { params: { limit } }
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

export const kbGetDocumentChunks = async (filename, limit = 100) => {
  const { data } = await api.get(`/workspace/kb/documents/${encodeURIComponent(filename)}/chunks`, {
    params: { limit },
  });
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
  return `${API_URL}/workspace/kb/file/${encodeURIComponent(filename)}`;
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

export const getGoogleDriveConnection = async (workspace = 'upload') => {
  const { data } = await api.get('/connectors/google-drive/connection', { params: { workspace } });
  return data;
};

export const startGoogleDriveOAuth = async (workspace = 'upload', { returnPath = null } = {}) => {
  const { data } = await api.get('/connectors/google-drive/oauth/start', {
    params: {
      workspace,
      ...(returnPath ? { return_path: returnPath } : {}),
    },
  });
  return data;
};

export const listGoogleDriveFiles = async ({
  workspace = 'upload',
  parentId = 'root',
  pageToken = null,
} = {}) => {
  const { data } = await api.get('/connectors/google-drive/files', {
    params: {
      workspace,
      parent_id: parentId,
      ...(pageToken ? { page_token: pageToken } : {}),
    },
  });
  return data;
};

export const importGoogleDriveToConversation = async (
  conversationId,
  selectedItems,
  { background = false } = {}
) => {
  const { data } = await api.post('/connectors/google-drive/import-to-conversation', {
    conversation_id: conversationId,
    selected_items: selectedItems,
    background,
  });
  return data;
};

export const getGoogleDriveImportJob = async (jobId) => {
  const { data } = await api.get(`/connectors/google-drive/import-jobs/${jobId}`);
  return data;
};

export const getGoogleDriveAccount = async (workspace = 'upload') => {
  const { data } = await api.get('/connectors/google-drive/account', { params: { workspace } });
  return data;
};

export const disconnectGoogleDrive = async (workspace = 'upload') => {
  const { data } = await api.delete('/connectors/google-drive/connection', { params: { workspace } });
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

export const adminModelUsage = async () => {
  const { data } = await api.get('/admin/models/usage');
  return data;
};

export const adminSetActiveModel = async (selection) => {
  const { data } = await api.put('/admin/models/active', selection);
  return data;
};

export const adminSetModelLimit = async (payload) => {
  const { data } = await api.put('/admin/models/limits', payload);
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

export const adminEvaluationSummary = async (runId = null, { signal } = {}) => {
  const { data } = await api.get('/admin/evaluation/summary', {
    params: runId ? { run_id: runId } : {},
    signal,
  });
  return data;
};

export const adminEvaluationMetrics = async (runId = null, { signal } = {}) => {
  const { data } = await api.get('/admin/evaluation/metrics', {
    params: runId ? { run_id: runId } : {},
    signal,
  });
  return data;
};

export const adminEvaluationResults = async (limit = 500, params = {}) => {
  const { data } = await api.get('/admin/evaluation/results', {
    params: { limit, ...params },
  });
  return data;
};

export const adminEvaluationLiveResults = async (limit = 50, { signal, includeDetails = false } = {}) => {
  const { data } = await api.get('/admin/evaluation/live-results', {
    params: { limit, include_details: includeDetails },
    signal,
  });
  return data;
};

export const adminEvaluationLiveResult = async (recordId) => {
  const { data } = await api.get(`/admin/evaluation/live-results/${encodeURIComponent(recordId)}`);
  return data;
};

export const adminStartBenchmark = async () => {
  const { data } = await api.post('/admin/evaluation/benchmark/start');
  return data;
};

export const adminBenchmarkStatus = async (runId, { includeSummary = true, signal } = {}) => {
  const { data } = await api.get(`/admin/evaluation/benchmark/status/${runId}`, {
    params: { include_summary: includeSummary },
    signal,
  });
  return data;
};

export const adminBenchmarkRuns = async ({ limit, offset, signal } = {}) => {
  const { data } = await api.get('/admin/evaluation/benchmark/runs', {
    params: {
      limit: limit ?? undefined,
      offset: offset || undefined,
    },
    signal,
  });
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

export const adminEvaluationQuestions = async ({ category, search, page = 1, pageSize = 20 } = {}) => {
  const { data } = await api.get('/admin/evaluation/questions', {
    params: { category: category || undefined, search: search || undefined, page, page_size: pageSize },
    headers: { 'Cache-Control': 'no-cache' },
  });
  return data;
};

export const adminRunBenchmarkQuestion = async (questionId, question) => {
  const { data } = await api.post(`/admin/evaluation/questions/${encodeURIComponent(questionId)}/run`, { question });
  return data;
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
