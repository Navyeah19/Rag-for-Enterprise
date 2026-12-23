import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import toast from 'react-hot-toast';
import {
  AlertCircle,
  CheckCircle2,
  ChevronRight,
  Cloud,
  ExternalLink,
  FileText,
  Folder,
  Link2Off,
  Loader2,
  RefreshCw,
  RotateCcw,
  Upload,
  X,
} from 'lucide-react';
import { formatFileSize } from '../hooks/useUploads';
import {
  API_URL,
  createConversation,
  disconnectGoogleDrive,
  getGoogleDriveAccount,
  getGoogleDriveConnection,
  getGoogleDriveImportJob,
  importGoogleDriveToConversation,
  listGoogleDriveFiles,
  startGoogleDriveOAuth,
} from '../services/api';

const CODE_EXTENSIONS = [
  '.py', '.java', '.js', '.jsx', '.mjs', '.cjs', '.ts', '.tsx', '.c', '.h', '.cpp',
  '.cc', '.cxx', '.hpp', '.cs', '.go', '.rs', '.php', '.rb', '.kt', '.kts', '.swift',
  '.scala', '.dart', '.sql', '.sh', '.bash', '.shell', '.ps1', '.html', '.htm', '.css',
  '.scss', '.less', '.vue', '.svelte', '.ipynb', '.json', '.xml', '.yaml', '.yml',
  '.toml', '.ini', '.conf', '.cfg', '.config', '.properties', '.gradle',
];
const GOOGLE_FOLDER_MIME = 'application/vnd.google-apps.folder';
const GOOGLE_EXPORT_LABELS = {
  'application/vnd.google-apps.document': 'Google Doc',
  'application/vnd.google-apps.presentation': 'Google Slides',
  'application/vnd.google-apps.spreadsheet': 'Google Sheet',
  'application/vnd.google-apps.drawing': 'Google Drawing',
};
const GOOGLE_EXPORTABLE_MIMES = new Set(Object.keys(GOOGLE_EXPORT_LABELS));
const SUPPORTED_DRIVE_EXTENSIONS = new Set([
  '.pdf', '.docx', '.txt', '.log', '.markdown', '.csv', '.tsv', '.parquet', '.xlsx',
  '.zip', '.pptx', '.md', '.rst', '.rtf',
  '.png', '.jpg', '.jpeg', '.webp', '.gif', '.json', '.xml', '.yaml', '.yml',
  '.toml', '.html', '.htm', '.css', '.scss', '.less', '.sql', '.sh', '.bash',
  '.ps1', '.env.example', 'dockerfile', 'makefile', 'cmakelists.txt', 'go.mod',
  'go.sum', 'requirements.txt', ...CODE_EXTENSIONS,
]);

const SPECIAL_FILE_NAMES = new Set([
  'dockerfile', 'makefile', 'cmakelists.txt', 'requirements.txt', 'go.mod', 'go.sum',
]);

const driveExtension = (name = '') => {
  const lower = (name || '').toLowerCase();
  if (SPECIAL_FILE_NAMES.has(lower) || lower.endsWith('.env.example')) return lower;
  const dot = lower.lastIndexOf('.');
  return dot >= 0 ? lower.slice(dot) : '';
};

const isDriveFolder = (item) => item?.mimeType === GOOGLE_FOLDER_MIME;
const isSupportedDriveItem = (item) =>
  isDriveFolder(item) || GOOGLE_EXPORTABLE_MIMES.has(item?.mimeType) || SUPPORTED_DRIVE_EXTENSIONS.has(driveExtension(item?.name));

const driveItemFormat = (item) => {
  if (!item) return '';
  if (isDriveFolder(item)) return 'Folder';
  if (GOOGLE_EXPORT_LABELS[item.mimeType]) return GOOGLE_EXPORT_LABELS[item.mimeType];
  const extension = driveExtension(item.name);
  if (!extension) return 'File';
  if (!extension.startsWith('.')) return extension.toUpperCase();
  return extension.slice(1).toUpperCase();
};

const driveStatusConfig = {
  not_connected: { label: 'Not connected', tone: 'text-muted border-border bg-white/[0.04]', icon: Cloud },
  connecting: { label: 'Connecting', tone: 'text-glow border-primary/30 bg-primary/10', icon: Loader2 },
  connected: { label: 'Connected', tone: 'text-success border-success/20 bg-success/10', icon: CheckCircle2 },
  expired: { label: 'Connection expired', tone: 'text-glow border-glow/20 bg-glow/10', icon: AlertCircle },
  error: { label: 'Connection failed', tone: 'text-error border-error/20 bg-error/10', icon: AlertCircle },
};

const DriveStatusBadge = ({ status = 'not_connected' }) => {
  const config = driveStatusConfig[status] || driveStatusConfig.not_connected;
  const Icon = config.icon;
  return (
    <span className={`inline-flex items-center gap-1.5 rounded-full border px-3 py-1 text-[0.8125rem] font-medium ${config.tone}`}>
      <Icon className={`w-3.5 h-3.5 ${status === 'connecting' ? 'animate-spin' : ''}`} />
      {config.label}
    </span>
  );
};

const ROOT_PATH = [{ id: 'root', name: 'My Drive' }];
const TERMINAL_JOB_STATUSES = new Set(['success', 'partial', 'failed']);
const PHASE_LABELS = {
  queued: 'Starting import...',
  discovering: 'Scanning Drive folders...',
  downloading: 'Downloading files...',
  downloaded: 'Preparing files for indexing...',
  ingesting: 'Indexing for Knowledge Chat...',
  completed: 'Finishing up...',
  failed: 'Import failed.',
};

const pollDriveImportJob = async (jobId, onProgress) => {
  const startedAt = Date.now();
  while (true) {
    const job = await getGoogleDriveImportJob(jobId);
    onProgress?.(job);
    if (TERMINAL_JOB_STATUSES.has(job.status)) return job;
    if (job.status === 'failed') return job;
    if (Date.now() - startedAt > 15 * 60 * 1000) {
      throw new Error('The Google Drive import is taking too long. Check the Upload File chat for progress.');
    }
    await new Promise((resolve) => setTimeout(resolve, 900));
  }
};

const needsBackgroundJob = (items) =>
  items.length > 10 || items.some((item) => isDriveFolder(item) || /\.zip$/i.test(item.name || ''));

// Drive imports always land in an Upload File conversation, which is the only
// workspace the import endpoint accepts.
const GoogleDriveConnector = ({ conversationId = null, onImported }) => {
  const [driveStatus, setDriveStatus] = useState('not_connected');
  const [driveMessage, setDriveMessage] = useState('');
  const [driveLoading, setDriveLoading] = useState(false);
  const [driveItems, setDriveItems] = useState([]);
  const [drivePath, setDrivePath] = useState(ROOT_PATH);
  const [selectedDriveItems, setSelectedDriveItems] = useState({});
  const [driveNextPageToken, setDriveNextPageToken] = useState(null);
  const [driveAccount, setDriveAccount] = useState(null);
  const [driveImporting, setDriveImporting] = useState(false);
  const [driveImportResult, setDriveImportResult] = useState(null);
  const [importProgress, setImportProgress] = useState(null);
  const [fallbackUrl, setFallbackUrl] = useState('');
  const [retrySelection, setRetrySelection] = useState([]);
  const popupRef = useRef(null);
  const expectedStateRef = useRef(null);
  const importedConversationRef = useRef(null);
  const nextPageTokenRef = useRef(null);
  const redirectOutcomeRef = useRef(
    typeof window === 'undefined' ? null : new URLSearchParams(window.location.search).get('google_drive')
  );

  const allowedOrigins = useMemo(() => {
    const origins = new Set();
    if (typeof window !== 'undefined') origins.add(window.location.origin);
    try {
      origins.add(new URL(API_URL, window.location.origin).origin);
    } catch {
      // Keep the page origin when the API URL cannot be parsed.
    }
    return origins;
  }, []);

  const refreshDriveConnection = useCallback(async () => {
    try {
      const data = await getGoogleDriveConnection('upload');
      setDriveStatus(data.status || (data.connected ? 'connected' : 'not_connected'));
      setDriveMessage(data.message || '');
      return data;
    } catch (error) {
      setDriveStatus('error');
      setDriveMessage(error.message);
      return null;
    }
  }, []);

  const loadDriveFolder = useCallback(async (parentId = 'root', append = false) => {
    setDriveLoading(true);
    // Keep the OAuth success notice visible while the first folder loads.
    setDriveMessage((prev) => (driveStatus === 'connected' ? prev : ''));
    try {
      const data = await listGoogleDriveFiles({
        workspace: 'upload',
        parentId,
        pageToken: append ? nextPageTokenRef.current : null,
      });
      setDriveItems((prev) => (append ? [...prev, ...(data.files || [])] : (data.files || [])));
      nextPageTokenRef.current = data.next_page_token || null;
      setDriveNextPageToken(data.next_page_token || null);
      setDriveStatus('connected');
    } catch (error) {
      const message = error.message || 'Failed to load Google Drive files.';
      setDriveMessage(message);
      if (/expired|reconnect|connect google drive/i.test(message)) {
        setDriveStatus('expired');
      } else {
        setDriveStatus('error');
      }
    } finally {
      setDriveLoading(false);
    }
  }, [driveStatus]);

  useEffect(() => {
    // A same-tab OAuth redirect carries the authoritative outcome; do not let
    // a concurrent connection lookup overwrite its status or message.
    if (redirectOutcomeRef.current) return;
    refreshDriveConnection();
  }, [refreshDriveConnection]);

  useEffect(() => {
    if (driveStatus !== 'connected') return;
    loadDriveFolder(drivePath[drivePath.length - 1]?.id || 'root');
  }, [driveStatus, drivePath, loadDriveFolder]);

  useEffect(() => {
    if (driveStatus !== 'connected') {
      setDriveAccount(null);
      return undefined;
    }
    let cancelled = false;
    getGoogleDriveAccount('upload')
      .then((account) => {
        if (!cancelled) setDriveAccount(account);
      })
      .catch(() => {
        // Account identity is informational; the connector still works without it.
      });
    return () => {
      cancelled = true;
    };
  }, [driveStatus]);

  useEffect(() => {
    if (driveStatus !== 'connecting') return undefined;
    const interval = setInterval(() => {
      const popup = popupRef.current;
      if (!popup) return;
      if (popup.closed) {
        clearInterval(interval);
        popupRef.current = null;
        setDriveStatus('not_connected');
        setDriveMessage('Google Drive connection was cancelled.');
      }
    }, 700);
    const timeout = setTimeout(() => {
      setDriveMessage('Still waiting for Google authorization. Complete the Google prompt or close it to cancel.');
    }, 120000);
    return () => {
      clearInterval(interval);
      clearTimeout(timeout);
    };
  }, [driveStatus]);

  useEffect(() => {
    const handleMessage = async (event) => {
      if (!allowedOrigins.has(event.origin)) return;
      const payload = event.data;
      if (!payload || payload.type !== 'querya:google-drive-oauth') return;
      if (popupRef.current && event.source && event.source !== popupRef.current) return;
      if (payload.state && expectedStateRef.current && payload.state !== expectedStateRef.current) return;
      expectedStateRef.current = null;
      popupRef.current = null;
      if (payload.ok) {
        setDriveStatus('connected');
        setDriveMessage(payload.message || 'Google Drive connected.');
        toast.success('Google Drive connected');
        setDrivePath(ROOT_PATH);
        await loadDriveFolder('root');
      } else {
        setDriveStatus('error');
        setDriveMessage(payload.message || 'Google Drive connection failed.');
        toast.error(payload.message || 'Google Drive connection failed');
      }
    };
    window.addEventListener('message', handleMessage);
    return () => window.removeEventListener('message', handleMessage);
  }, [allowedOrigins, loadDriveFolder]);

  // Same-tab fallback: the callback redirects here with the outcome.
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const outcome = params.get('google_drive');
    if (!outcome) return;
    const message = params.get('google_drive_message') || '';
    params.delete('google_drive');
    params.delete('google_drive_message');
    const query = params.toString();
    window.history.replaceState(
      {},
      '',
      `${window.location.pathname}${query ? `?${query}` : ''}${window.location.hash || ''}`
    );
    if (outcome === 'connected') {
      setDriveStatus('connected');
      setDriveMessage(message || 'Google Drive connected.');
      toast.success('Google Drive connected');
      setDrivePath(ROOT_PATH);
    } else {
      setDriveStatus('error');
      setDriveMessage(message || 'Google Drive connection failed.');
      toast.error(message || 'Google Drive connection failed');
    }
  }, []);

  const selectedDriveValues = useMemo(() => Object.values(selectedDriveItems), [selectedDriveItems]);
  const selectedCount = selectedDriveValues.length;
  const selectedBytes = useMemo(
    () =>
      selectedDriveValues.reduce((total, item) => {
        if (isDriveFolder(item)) return total;
        const size = Number(item.size || 0);
        return Number.isFinite(size) ? total + size : total;
      }, 0),
    [selectedDriveValues]
  );

  const oauthReturnPath = useMemo(() => {
    const params = new URLSearchParams(window.location.search);
    params.delete('google_drive');
    params.delete('google_drive_message');
    if (!params.get('tab')) params.set('tab', 'connectors');
    const query = params.toString();
    return `${window.location.pathname}${query ? `?${query}` : ''}`;
  }, []);

  const handleConnectGoogleDrive = useCallback(async () => {
    setDriveStatus('connecting');
    setDriveMessage('');
    setFallbackUrl('');
    expectedStateRef.current = null;

    // The popup must be opened inside the click gesture; navigating it later
    // (after the OAuth URL request resolves) keeps browsers from blocking it.
    const width = 640;
    const height = 760;
    const left = Math.max(0, Math.round(window.screenX + (window.outerWidth - width) / 2));
    const top = Math.max(0, Math.round(window.screenY + (window.outerHeight - height) / 2));
    let popup = null;
    try {
      popup = window.open('', 'querya-google-drive-oauth', `popup=yes,width=${width},height=${height},left=${left},top=${top}`);
    } catch {
      popup = null;
    }
    popupRef.current = popup;

    try {
      const data = await startGoogleDriveOAuth('upload', { returnPath: oauthReturnPath });
      expectedStateRef.current = data.state || null;
      if (!popup || popup.closed) {
        popupRef.current = null;
        setDriveStatus('error');
        setFallbackUrl(data.authorization_url);
        setDriveMessage('Popup was blocked. Allow popups and retry, or continue in this tab.');
        toast.error('Popup was blocked. Continue in this tab instead.');
        return;
      }
      popup.location.href = data.authorization_url;
      popup.focus?.();
    } catch (error) {
      try {
        popup?.close();
      } catch {
        // Ignore close failures on a blocked/closed popup.
      }
      popupRef.current = null;
      setDriveStatus('error');
      setDriveMessage(error.message);
      toast.error(error.message);
    }
  }, [oauthReturnPath]);

  const handleContinueInThisTab = useCallback(() => {
    if (!fallbackUrl) return;
    window.location.assign(fallbackUrl);
  }, [fallbackUrl]);

  const handleDisconnectGoogleDrive = useCallback(async () => {
    try {
      await disconnectGoogleDrive('upload');
      setDriveStatus('not_connected');
      setDriveMessage('');
      setDriveItems([]);
      setDriveAccount(null);
      nextPageTokenRef.current = null;
      setDrivePath(ROOT_PATH);
      setSelectedDriveItems({});
      setDriveImportResult(null);
      setImportProgress(null);
      setRetrySelection([]);
      setFallbackUrl('');
      toast.success('Google Drive disconnected');
    } catch (error) {
      toast.error(error.message);
    }
  }, []);

  const handleOpenFolder = useCallback((item) => {
    setDrivePath((prev) => [...prev, { id: item.id, name: item.name }]);
  }, []);

  const handleBreadcrumb = useCallback((index) => {
    setDrivePath((prev) => prev.slice(0, index + 1));
  }, []);

  const toggleDriveItem = useCallback((item) => {
    setSelectedDriveItems((prev) => {
      const next = { ...prev };
      if (next[item.id]) {
        delete next[item.id];
      } else {
        next[item.id] = {
          id: item.id,
          name: item.name,
          mimeType: item.mimeType,
          size: item.size,
        };
      }
      return next;
    });
  }, []);

  const removeDriveItem = useCallback((itemId) => {
    setSelectedDriveItems((prev) => {
      if (!prev[itemId]) return prev;
      const next = { ...prev };
      delete next[itemId];
      return next;
    });
  }, []);

  const finishImport = useCallback(
    (result, targetConversationId) => {
      setDriveImportResult(result);
      setSelectedDriveItems({});
      const importedCount = result.imported_count || 0;
      const failedFiles = result.failed_files || [];
      const skippedCount = result.skipped_count || 0;
      setRetrySelection(
        failedFiles
          .filter((item) => item.file_id)
          .map((item) => ({ id: item.file_id, name: item.file_name || 'Drive file' }))
      );
      if (importedCount > 0) {
        toast.success(`${importedCount} Google Drive file${importedCount > 1 ? 's' : ''} imported`);
      }
      if (skippedCount > 0) {
        toast.success(`${skippedCount} unchanged file${skippedCount > 1 ? 's were' : ' was'} skipped`);
      }
      if (failedFiles.length > 0) {
        const names = failedFiles.slice(0, 3).map((item) => item.file_name || 'Unknown file').join(', ');
        toast.error(
          `${failedFiles.length} item${failedFiles.length > 1 ? 's' : ''} failed${names ? `: ${names}` : ''}${
            failedFiles.length > 3 ? ' …' : ''
          }`
        );
      }
      if (importedCount === 0) {
        toast.error(
          skippedCount > 0
            ? 'Nothing new to import. Every selected file is already up to date.'
            : 'Nothing was imported. The selected files could not be ingested.'
        );
        return;
      }
      onImported?.({ conversationId: targetConversationId, result });
    },
    [onImported]
  );

  const runImport = useCallback(
    async (items) => {
      if (!items.length) {
        toast.error('Select one or more Google Drive files or folders to import.');
        return;
      }
      setDriveImporting(true);
      setDriveImportResult(null);
      setImportProgress({ phase: 'queued', total: 0, completed: 0, failed: 0, skipped: 0 });
      try {
        let targetConversationId = conversationId || importedConversationRef.current;
        if (!targetConversationId) {
          const conversation = await createConversation('upload', 'Google Drive import');
          targetConversationId = conversation.id;
          importedConversationRef.current = targetConversationId;
        }
        let result;
        if (needsBackgroundJob(items)) {
          const started = await importGoogleDriveToConversation(targetConversationId, items, { background: true });
          result = await pollDriveImportJob(started.job_id, (job) => setImportProgress(job));
          if (result.status === 'failed') {
            throw new Error(result.message || 'The Google Drive import failed.');
          }
        } else {
          result = await importGoogleDriveToConversation(targetConversationId, items);
        }
        finishImport(result, targetConversationId);
      } catch (error) {
        toast.error(error.message);
        setDriveImportResult({
          imported_count: 0,
          failed_count: 1,
          imported_files: [],
          failed_files: [{ file_name: 'Google Drive import', error: error.message }],
        });
      } finally {
        setDriveImporting(false);
        setImportProgress(null);
      }
    },
    [conversationId, finishImport]
  );

  const handleImportFromDrive = useCallback(() => {
    runImport(selectedDriveValues);
  }, [runImport, selectedDriveValues]);

  const progressPercent = useMemo(() => {
    if (!importProgress) return 0;
    const total = Number(importProgress.total || 0);
    if (!total) return importProgress.phase === 'discovering' ? 8 : 0;
    const done = Number(importProgress.completed || 0) + Number(importProgress.failed || 0);
    return Math.max(4, Math.min(100, Math.round((done / total) * 100)));
  }, [importProgress]);

  return (
    <section className="drive-workspace">
      <header className="drive-workspace-header">
        <div>
          <p className="drive-eyebrow">Connector</p>
          <div className="mt-1.5 flex flex-wrap items-center gap-3">
            <h2 className="text-[1.375rem] sm:text-2xl font-semibold tracking-tight text-white">Google Drive</h2>
            <DriveStatusBadge status={driveStatus} />
          </div>
          <p className="mt-2 text-[0.9375rem] text-secondary-text leading-relaxed">Browse your files and bring selected knowledge into a private chat.</p>
          {driveAccount?.email && (
            <p className="mt-1.5 text-sm text-muted">
              Signed in as {driveAccount.name ? `${driveAccount.name} · ` : ''}{driveAccount.email}
            </p>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2.5">
          {driveStatus !== 'connected' ? (
            <button type="button" onClick={handleConnectGoogleDrive} className="drive-primary-action">
              {driveStatus === 'connecting' ? <Loader2 className="h-4 w-4 animate-spin" /> : <ExternalLink className="h-4 w-4" />}
              {driveStatus === 'connecting' ? 'Connecting...' : 'Connect Drive'}
            </button>
          ) : (
            <>
              <button type="button" onClick={() => loadDriveFolder(drivePath[drivePath.length - 1]?.id || 'root')} className="drive-secondary-action">
                <RefreshCw className={`h-4 w-4 ${driveLoading ? 'animate-spin' : ''}`} /> Refresh files
              </button>
              <button type="button" onClick={handleDisconnectGoogleDrive} className="drive-secondary-action drive-disconnect-action">
                <Link2Off className="h-4 w-4" /> Disconnect
              </button>
            </>
          )}
          {fallbackUrl && driveStatus !== 'connected' && (
            <button type="button" onClick={handleContinueInThisTab} className="drive-secondary-action">
              <ExternalLink className="h-4 w-4" /> Continue here
            </button>
          )}
        </div>
      </header>

      {driveMessage && (
        <p className={`my-4 border-l-2 pl-3.5 text-sm leading-relaxed ${driveStatus === 'error' ? 'border-error text-error' : driveStatus === 'expired' ? 'border-glow text-glow' : 'border-white/20 text-secondary-text'}`}>
          {driveMessage}
        </p>
      )}

      {driveStatus === 'connected' && (
        <>
          <div className="drive-browser-heading">
            <div>
              <p className="text-[0.8125rem] font-semibold uppercase tracking-[0.12em] text-muted">Browse files</p>
              <div className="mt-2 flex flex-wrap items-center gap-1.5 text-[0.9375rem] text-secondary-text">
                {drivePath.map((entry, index) => (
                  <button key={entry.id} type="button" onClick={() => handleBreadcrumb(index)} className="inline-flex items-center gap-1.5 hover:text-white transition-colors">
                    {index > 0 && <ChevronRight className="h-3.5 w-3.5 text-muted" />}
                    <span className={index === drivePath.length - 1 ? 'text-white' : ''}>{entry.name}</span>
                  </button>
                ))}
              </div>
            </div>
            <span className="text-sm text-muted">{driveLoading ? 'Loading…' : `${driveItems.length} ${driveItems.length === 1 ? 'item' : 'items'}`}</span>
          </div>

          {driveLoading ? (
            <div className="flex items-center justify-center gap-2.5 py-14 text-[0.9375rem] text-muted">
              <Loader2 className="h-5 w-5 animate-spin" /> Loading Google Drive files...
            </div>
          ) : driveItems.length === 0 ? (
            <p className="py-14 text-center text-[0.9375rem] text-muted">No files found in this folder.</p>
          ) : (
            <div className="drive-file-grid">
              {driveItems.map((item) => {
                const folder = isDriveFolder(item);
                const selectable = isSupportedDriveItem(item);
                const selected = Boolean(selectedDriveItems[item.id]);
                return (
                  <article key={item.id} className={`drive-file-item ${selected ? 'is-selected' : ''} ${!selectable ? 'is-unsupported' : ''}`}>
                    <div className="flex items-start justify-between gap-3">
                      <span className="drive-file-icon">
                        {folder ? <Folder className="h-5 w-5" /> : <FileText className="h-5 w-5" />}
                      </span>
                      <input
                        type="checkbox"
                        aria-label={`Select ${item.name}`}
                        checked={selected}
                        disabled={!selectable}
                        onChange={() => toggleDriveItem(item)}
                        className="mt-1 h-4 w-4 accent-[rgb(var(--primary-rgb))]"
                      />
                    </div>
                    <button type="button" onClick={() => (folder ? handleOpenFolder(item) : toggleDriveItem(item))} className="mt-4 block w-full min-w-0 text-left">
                      <p className="truncate text-[0.9375rem] font-medium text-white" title={item.name}>{item.name}</p>
                      <p className="mt-1 text-[0.8125rem] text-muted">
                        {folder ? 'Folder' : driveItemFormat(item)}
                        {!folder && Number(item.size || 0) > 0 && ` · ${formatFileSize(Number(item.size))}`}
                        {!selectable && ' · Unsupported'}
                      </p>
                    </button>
                  </article>
                );
              })}
            </div>
          )}

          {driveNextPageToken && !driveLoading && (
            <button type="button" onClick={() => loadDriveFolder(drivePath[drivePath.length - 1]?.id || 'root', true)} className="drive-load-more">
              Load more files
            </button>
          )}

          <div className={`drive-selection-bar ${selectedCount > 0 ? 'has-selection' : ''}`}>
            <div className="min-w-0">
              <p className="text-[0.9375rem] font-medium text-white">
                {selectedCount === 0 ? 'Choose files to import' : `${selectedCount} item${selectedCount === 1 ? '' : 's'} selected`}
                {selectedBytes > 0 && ` · ${formatFileSize(selectedBytes)}`}
              </p>
              <p className="mt-1 text-sm text-muted">Selected files open in a private chat and become searchable in Knowledge Chat.</p>
              {selectedDriveValues.length > 0 && (
                <div className="mt-3 flex max-h-20 flex-wrap gap-2 overflow-y-auto">
                  {selectedDriveValues.map((item) => (
                    <span key={item.id} className="inline-flex max-w-full items-center gap-1.5 rounded-full border border-white/10 px-3 py-1 text-[0.8125rem] text-secondary-text">
                      <span className="max-w-52 truncate">{item.name}</span>
                      <button type="button" onClick={() => removeDriveItem(item.id)} aria-label={`Remove ${item.name}`} className="text-muted hover:text-error">
                        <X className="h-3.5 w-3.5" />
                      </button>
                    </span>
                  ))}
                </div>
              )}
            </div>
            <button type="button" onClick={handleImportFromDrive} disabled={driveImporting || selectedCount === 0} className="drive-primary-action shrink-0 disabled:cursor-not-allowed disabled:opacity-40">
              {driveImporting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Upload className="h-4 w-4" />}
              {driveImporting ? 'Importing...' : 'Import and open chat'}
            </button>
          </div>

          {driveImporting && importProgress && (
            <div className="mt-4 space-y-2" data-testid="drive-import-progress">
              <p className="text-sm text-muted">
                {PHASE_LABELS[importProgress.phase] || 'Importing...'}
                {Number(importProgress.total || 0) > 0 ? ` ${importProgress.completed || 0}/${importProgress.total} processed` : ''}
                {Number(importProgress.failed || 0) > 0 ? ` · ${importProgress.failed} failed` : ''}
                {Number(importProgress.skipped || 0) > 0 ? ` · ${importProgress.skipped} skipped` : ''}
              </p>
              <div className="h-1.5 overflow-hidden rounded-full bg-white/10">
                <div className="h-full bg-[rgb(var(--primary-rgb))] transition-all" style={{ width: `${progressPercent}%` }} />
              </div>
              {importProgress.current_file && <p className="truncate text-sm text-muted">Working on {importProgress.current_file}</p>}
            </div>
          )}

          {driveImportResult && (
            <div className="mt-5 border-t border-white/10 pt-4">
              <p className="text-[0.9375rem] font-medium text-white">
                Imported {driveImportResult.imported_count || 0}, failed {driveImportResult.failed_count || 0}
                {driveImportResult.skipped_count ? `, skipped ${driveImportResult.skipped_count}` : ''}
              </p>
              <div className="mt-2 space-y-1">
                {(driveImportResult.imported_files || []).map((item) => <p key={`${item.filename}-${item.size}`} className="truncate text-sm text-success">{item.filename}: {item.message}</p>)}
                {(driveImportResult.failed_files || []).map((item) => <p key={`${item.file_id || item.file_name}-${item.error}`} className="truncate text-sm text-error">{item.file_name || 'Unknown file'}: {item.error}</p>)}
                {(driveImportResult.skipped_files || []).map((item) => <p key={`${item.file_id || item.file_name}-skip`} className="truncate text-sm text-muted">{item.file_name || 'File'} skipped: {item.reason || 'unchanged'}</p>)}
              </div>
              {retrySelection.length > 0 && !driveImporting && (
                <button type="button" onClick={() => runImport(retrySelection)} className="drive-secondary-action mt-3">
                  <RotateCcw className="h-4 w-4" /> Retry failed ({retrySelection.length})
                </button>
              )}
            </div>
          )}
        </>
      )}
    </section>
  );
};

export default GoogleDriveConnector;
