import { describe, it, expect, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import UploadPanel from '../UploadPanel';

const baseProps = {
  conversationId: 'conv-1',
  files: [],
  storageUsed: 2048,
  uploading: false,
  uploadProgress: 0,
  onUpload: vi.fn(),
  onRemove: vi.fn(),
  onReindex: vi.fn(),
  onClearAll: vi.fn(),
};

const renderPanel = (overrides = {}) =>
  render(<UploadPanel {...baseProps} {...overrides} />);

const zipFile = {
  id: 'f-1',
  filename: 'service.zip',
  size: 4096,
  status: 'indexed',
  metadata: {
    ingestion_report: {
      discovered: 4,
      indexed: 3,
      skipped: 1,
      excluded: 0,
      failed: 0,
      languages: { python: 2, yaml: 1 },
      entries: [{ path: 'secrets/token.txt', status: 'excluded', reason: 'Denied by policy' }],
    },
  },
};

describe('UploadPanel', () => {
  it('keeps the Google Drive connector out of the upload chat', () => {
    renderPanel();

    expect(screen.getByRole('heading', { name: 'Upload documents' })).toBeInTheDocument();
    expect(screen.queryByText(/google drive/i)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /connect google drive/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /import/i })).not.toBeInTheDocument();
  });

  it('renders the dropzone, accepted formats and storage usage', () => {
    renderPanel();

    expect(screen.getByText(/drag & drop zip archives, source code, or supported documents/i)).toBeInTheDocument();
    expect(screen.getByText('Private to this conversation')).toBeInTheDocument();
    expect(screen.getByText('Storage Used')).toBeInTheDocument();
    expect(screen.getByText('2.0 KB')).toBeInTheDocument();
    const input = document.querySelector('input[type="file"]');
    expect(input).toBeTruthy();
    expect(input.accept).toContain('.zip');
    expect(input.accept).toContain('.py');
  });

  it('lists uploaded files with their ingestion report and acting on them', () => {
    renderPanel({ files: [zipFile] });

    expect(screen.getByText('Uploaded Files (1)')).toBeInTheDocument();
    expect(screen.getByText('service.zip')).toBeInTheDocument();
    expect(screen.getByText('Documents indexed & ready')).toBeInTheDocument();
    expect(screen.getByText(/4 files in archive/)).toBeInTheDocument();
    expect(screen.getByText('Languages: python, yaml')).toBeInTheDocument();
    expect(screen.getByText('secrets/token.txt: Denied by policy')).toBeInTheDocument();

    fireEvent.click(screen.getByTitle('Re-index file'));
    expect(baseProps.onReindex).toHaveBeenCalledWith('conv-1', 'service.zip');

    fireEvent.click(screen.getByTitle('Remove file'));
    expect(baseProps.onRemove).toHaveBeenCalledWith('conv-1', 'service.zip');

    fireEvent.click(screen.getByText('Clear Uploads'));
    expect(baseProps.onClearAll).toHaveBeenCalledWith('conv-1');
  });

  it('shows an empty state and blocks uploads until a conversation exists', () => {
    renderPanel({ conversationId: null, files: [] });

    expect(screen.getByText('No files uploaded yet')).toBeInTheDocument();
    expect(screen.getByText('Start a chat to enable uploads')).toBeInTheDocument();
    expect(screen.queryByText('Clear All')).not.toBeInTheDocument();
  });
});
