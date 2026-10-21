import { useCallback } from 'react';
import { motion } from 'framer-motion';
import { useDropzone } from 'react-dropzone';
import { Upload, FileText, HardDrive, X, Trash2, CheckCircle2, RefreshCw } from 'lucide-react';
import { formatFileSize } from '../hooks/useUploads';

const CODE_EXTENSIONS = [
  '.py', '.java', '.js', '.jsx', '.mjs', '.cjs', '.ts', '.tsx', '.c', '.h', '.cpp',
  '.cc', '.cxx', '.hpp', '.cs', '.go', '.rs', '.php', '.rb', '.kt', '.kts', '.swift',
  '.scala', '.dart', '.sql', '.sh', '.bash', '.shell', '.ps1', '.html', '.htm', '.css',
  '.scss', '.less', '.vue', '.json', '.xml', '.yaml', '.yml', '.toml', '.ini', '.conf',
  '.cfg', '.config', '.properties', '.gradle',
];

const IngestionReport = ({ report }) => {
  if (!report) return null;
  const languages = Object.keys(report.languages || {});
  const problems = (report.entries || []).filter((entry) => entry.status !== 'indexed');
  return (
    <div className="mt-2 pl-6 space-y-1">
      <p className="text-[10px] text-muted">
        {report.discovered} files in archive · {report.indexed} indexed, {report.skipped} skipped,
        {report.excluded} excluded, {report.failed} failed
      </p>
      {languages.length > 0 && <p className="text-[10px] text-muted">Languages: {languages.join(', ')}</p>}
      {problems.slice(0, 3).map((entry) => (
        <p key={`${entry.path}-${entry.status}`} className="text-[10px] text-muted truncate">
          {entry.path}: {entry.reason || entry.status}
        </p>
      ))}
      {problems.length > 3 && <p className="text-[10px] text-muted">…and {problems.length - 3} more</p>}
      {report.entries_truncated && <p className="text-[10px] text-muted">Details truncated.</p>}
    </div>
  );
};

const UploadPanel = ({
  conversationId,
  files,
  storageUsed,
  uploading,
  uploadProgress,
  onUpload,
  onRemove,
  onReindex,
  onClearAll,
}) => {
  const onDrop = useCallback(
    (acceptedFiles) => {
      if (acceptedFiles.length > 0 && conversationId) onUpload(conversationId, acceptedFiles);
    },
    [conversationId, onUpload]
  );

  const { getRootProps, getInputProps, isDragActive } = useDropzone({
    onDrop,
    accept: {
      'application/pdf': ['.pdf'],
      'application/vnd.openxmlformats-officedocument.wordprocessingml.document': ['.docx'],
      'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet': ['.xlsx'],
      'application/vnd.openxmlformats-officedocument.presentationml.presentation': ['.pptx'],
      'application/msword': ['.doc'],
      'text/csv': ['.csv'],
      'application/zip': ['.zip'],
      'application/x-zip-compressed': ['.zip'],
      'image/png': ['.png'],
      'image/jpeg': ['.jpg', '.jpeg'],
      'image/webp': ['.webp'],
      'text/plain': ['.txt', '.md', '.rst', '.env.example', 'requirements.txt', 'Dockerfile', ...CODE_EXTENSIONS],
      'text/markdown': ['.md', '.rst'],
      'text/javascript': ['.js', '.jsx', '.mjs', '.cjs'],
      'application/javascript': ['.js', '.jsx', '.mjs', '.cjs'],
      'application/typescript': ['.ts', '.tsx'],
      'application/json': ['.json'],
      'application/xml': ['.xml'],
      'application/x-yaml': ['.yaml', '.yml'],
      'text/yaml': ['.yaml', '.yml'],
      'text/html': ['.html', '.htm'],
      'text/css': ['.css', '.scss', '.less'],
      'text/x-python': ['.py'],
      'text/x-java-source': ['.java'],
      'text/x-c': ['.c', '.cpp', '.cc', '.cxx', '.h', '.hpp'],
      'text/x-sh': ['.sh', '.bash', '.shell'],
      'text/x-sql': ['.sql'],
      'application/octet-stream': CODE_EXTENSIONS,
    },
    disabled: uploading || !conversationId,
  });

  return (
    <motion.aside
      initial={{ x: 20, opacity: 0 }}
      animate={{ x: 0, opacity: 1 }}
      transition={{ duration: 0.4 }}
      className="querya-right-panel flex flex-col h-full w-full min-w-0 overflow-hidden"
    >
      <div className="p-5 border-b border-border">
        <h2 className="text-sm font-semibold text-white">Upload documents</h2>
        <p className="text-[10px] text-muted mt-0.5">
          {conversationId ? 'Private to this conversation' : 'Start a chat to enable uploads'}
        </p>
      </div>

      <div className="flex-1 overflow-y-auto p-4 space-y-5">
        <div
          {...getRootProps()}
          className={`relative p-6 rounded-card border-2 border-dashed transition-all cursor-pointer ${
            isDragActive
              ? 'border-primary bg-primary/10'
              : 'border-border hover:border-primary/40 hover:bg-white/[0.03]'
          } ${uploading || !conversationId ? 'pointer-events-none opacity-60' : ''}`}
        >
          <input {...getInputProps()} />
          <div className="flex flex-col items-center gap-2 text-center">
            <div className="w-10 h-10 rounded-xl bg-primary/20 flex items-center justify-center">
              <Upload className="w-5 h-5 text-primary" />
            </div>
            <p className="text-xs text-secondary-text">
              {isDragActive ? 'Drop files here...' : 'Drag & drop ZIP archives, source code, or supported documents'}
            </p>
            <p className="text-[10px] text-muted">or click to browse</p>
          </div>

          {uploading && (
            <div className="absolute inset-x-4 bottom-3">
              <div className="h-1.5 bg-white/10 rounded-full overflow-hidden">
                <motion.div
                  className="h-full bg-gradient-to-r from-primary to-secondary"
                  initial={{ width: 0 }}
                  animate={{ width: `${uploadProgress}%` }}
                />
              </div>
              <p className="text-[10px] text-muted text-center mt-1">{uploadProgress}%</p>
            </div>
          )}
        </div>

        <div className="flex items-center justify-between p-3 rounded-xl bg-white/[0.04] border border-border">
          <div className="flex items-center gap-2">
            <HardDrive className="w-4 h-4 text-primary" />
            <span className="text-xs text-muted">Storage Used</span>
          </div>
          <span className="text-sm font-medium text-white">{formatFileSize(storageUsed)}</span>
        </div>

        {files.length > 0 && (
          <div className="flex items-center gap-2 px-3 py-2 rounded-xl bg-success/10 border border-success/20">
            <CheckCircle2 className="w-4 h-4 text-success" />
            <span className="text-xs text-success">Documents indexed &amp; ready</span>
          </div>
        )}

        <div>
          <div className="flex items-center justify-between mb-3">
            <p className="text-[10px] uppercase tracking-widest text-muted">
              Uploaded Files ({files.length})
            </p>
            {files.length > 0 && (
              <button
                onClick={() => conversationId && onClearAll(conversationId)}
                className="flex items-center gap-1 text-[10px] text-muted hover:text-error transition-colors"
              >
                <Trash2 className="w-3 h-3" />
                Clear All
              </button>
            )}
          </div>

          {files.length === 0 ? (
            <p className="text-xs text-muted text-center py-6">No files uploaded yet</p>
          ) : (
            <div className="space-y-2">
              {files.map((file) => (
                <motion.div
                  key={file.id || file.filename}
                  initial={{ opacity: 0, x: 10 }}
                  animate={{ opacity: 1, x: 0 }}
                  className="p-2.5 rounded-xl bg-white/[0.04] border border-border group"
                >
                  <div className="flex items-center gap-2.5">
                    <FileText className="w-4 h-4 text-primary flex-shrink-0" />
                    <div className="flex-1 min-w-0">
                      <p className="text-xs text-white truncate">{file.filename || file.name}</p>
                      <p className="text-[10px] text-muted">
                        {formatFileSize(file.size)}
                        {file.status && file.status !== 'indexed' ? ` · ${file.status}` : ''}
                      </p>
                    </div>
                    {conversationId && (
                      <button
                        onClick={() => onReindex(conversationId, file.filename || file.name)}
                        className="p-1 text-muted hover:text-primary opacity-0 group-hover:opacity-100 transition-all"
                        title="Re-index file"
                      >
                        <RefreshCw className="w-3.5 h-3.5" />
                      </button>
                    )}
                    <button
                      onClick={() => onRemove(conversationId, file.filename || file.name)}
                      className="p-1 text-muted hover:text-error opacity-0 group-hover:opacity-100 transition-all"
                      title="Remove file"
                    >
                      <X className="w-3.5 h-3.5" />
                    </button>
                  </div>
                  <IngestionReport report={file.metadata?.ingestion_report} />
                </motion.div>
              ))}
            </div>
          )}
        </div>
      </div>

      {files.length > 0 && conversationId && (
        <div className="p-4 border-t border-border">
          <motion.button
            whileHover={{ scale: 1.02 }}
            whileTap={{ scale: 0.98 }}
            onClick={() => onClearAll(conversationId)}
            className="w-full flex items-center justify-center gap-2 px-4 py-2.5 rounded-xl text-xs font-medium text-error bg-error/10 border border-error/20 hover:bg-error/20 transition-colors"
          >
            <Trash2 className="w-3.5 h-3.5" />
            Clear Uploads
          </motion.button>
        </div>
      )}
    </motion.aside>
  );
};

export default UploadPanel;
