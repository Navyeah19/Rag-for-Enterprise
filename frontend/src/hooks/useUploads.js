import { useState, useCallback } from 'react';
import toast from 'react-hot-toast';
import {
  clearConversationFiles,
  deleteConversationFile,
  getConversationFiles,
  reindexConversationFile,
  uploadConversationFile,
} from '../services/api';

export const formatFileSize = (bytes) => {
  if (!bytes || bytes < 1024) return `${bytes || 0} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
};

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
      if (!conversationId || !filesToUpload?.length) return;

      setUploading(true);
      setUploadProgress(0);

      let succeeded = 0;
      for (const file of filesToUpload) {
        try {
          await uploadConversationFile(conversationId, file, setUploadProgress);
          succeeded += 1;
        } catch (error) {
          toast.error(`Failed to upload ${file.name}: ${error.message}`);
        }
      }

      setUploading(false);
      setUploadProgress(0);
      if (succeeded > 0) toast.success(`${succeeded} file${succeeded > 1 ? 's' : ''} uploaded and indexed`);
      await fetchFiles(conversationId);
    },
    [fetchFiles]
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
