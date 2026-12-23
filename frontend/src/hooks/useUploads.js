import { useState, useCallback } from 'react';
import toast from 'react-hot-toast';
import {
  clearConversationFiles,
  deleteConversationFile,
  getConversationFiles,
  reindexConversationFile,
  uploadConversationFiles,
} from '../services/api';
import { MAX_CHAT_UPLOAD_FILES } from '../utils/uploadTypes';

export const formatFileSize = (bytes) => {
  if (!bytes || bytes < 1024) return `${bytes || 0} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
};

const uploadError = (error) => error?.response?.data?.detail || error?.message || 'Upload failed';

export const useUploads = () => {
  const [files, setFiles] = useState([]);
  const [storageUsed, setStorageUsed] = useState(0);
  const [uploading, setUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);

  const fetchFiles = useCallback(async (conversationId) => {
    if (!conversationId) {
      setFiles([]);
      setStorageUsed(0);
      return;
    }
    try {
      const data = await getConversationFiles(conversationId);
      setFiles(data.files || []);
      setStorageUsed(data.storage_used || 0);
    } catch {
      setFiles([]);
      setStorageUsed(0);
    }
  }, []);

  const uploadFiles = useCallback(
    async (conversationId, filesToUpload) => {
      if (!conversationId || uploading || !filesToUpload?.length) return;
      if (filesToUpload.length > MAX_CHAT_UPLOAD_FILES) {
        toast.error(`Choose up to ${MAX_CHAT_UPLOAD_FILES} files at a time.`);
        return;
      }

      setUploading(true);
      setUploadProgress(0);

      let succeeded = 0;
      let queued = 0;
      let duplicates = 0;
      const failures = [];
      const nameCounts = new Map();
      const uniqueFiles = filesToUpload.map((file) => {
        const count = (nameCounts.get(file.name) || 0) + 1;
        nameCounts.set(file.name, count);
        if (count === 1) return file;
        const extensionIndex = file.name.lastIndexOf('.');
        const hasExtension = extensionIndex > 0;
        const base = hasExtension ? file.name.slice(0, extensionIndex) : file.name;
        const extension = hasExtension ? file.name.slice(extensionIndex) : '';
        return new File([file], `${base} (${count})${extension}`, { type: file.type, lastModified: file.lastModified });
      });
      // Preserve every selected file. The backend content hash will identify
      // true duplicates; same-named but different files get distinct names.
      try {
        const response = await uploadConversationFiles(conversationId, uniqueFiles, setUploadProgress);
        for (const result of response?.results || []) {
          if (result.status === 'duplicate') duplicates += 1;
          else if (result.status === 'indexed') succeeded += 1;
          else if (result.status === 'queued' || result.status === 'processing') queued += 1;
          else failures.push(`${result.filename || 'File'}: ${result.message || 'Upload failed.'}`);
        }
      } finally {
        setUploading(false);
        setUploadProgress(0);
      }

      if (succeeded > 0) toast.success(`${succeeded} file${succeeded > 1 ? 's' : ''} uploaded and indexed`);
      if (queued > 0) toast.success(`${queued} file${queued > 1 ? 's' : ''} uploaded. Indexing in the background.`);
      if (duplicates > 0) toast(` ${duplicates} file${duplicates > 1 ? 's' : ''} already uploaded and were skipped`);
      if (failures.length > 0) {
        failures.slice(0, 3).forEach((message) => toast.error(message));
        if (failures.length > 3) toast.error(`${failures.length - 3} more files failed.`);
      }
      await fetchFiles(conversationId);
    },
    [fetchFiles, uploading]
  );

  const removeFile = useCallback(
    async (conversationId, filename) => {
      try {
        await deleteConversationFile(conversationId, filename);
        toast.success('File removed');
        await fetchFiles(conversationId);
      } catch (error) {
        toast.error(error.message);
      }
    },
    [fetchFiles]
  );

  const reindexFile = useCallback(
    async (conversationId, filename) => {
      try {
        await reindexConversationFile(conversationId, filename);
        toast.success(`${filename} re-indexed`);
        await fetchFiles(conversationId);
      } catch (error) {
        toast.error(error.message);
      }
    },
    [fetchFiles]
  );

  const clearAll = useCallback(
    async (conversationId) => {
      try {
        await clearConversationFiles(conversationId);
        setFiles([]);
        setStorageUsed(0);
        toast.success('All uploads cleared');
      } catch (error) {
        toast.error(error.message);
      }
    },
    []
  );

  return {
    files,
    storageUsed,
    uploading,
    uploadProgress,
    fetchFiles,
    uploadFiles,
    removeFile,
    reindexFile,
    clearAll,
  };
};
