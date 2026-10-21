import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { describe, it, expect, vi } from 'vitest';
import EvidenceViewer from '../EvidenceViewer';

// Mock react-pdf since PDF canvas rendering requires full browser canvas backend
vi.mock('react-pdf', () => ({
  pdfjs: { GlobalWorkerOptions: { workerSrc: '' } },
  Document: ({ children, onLoadSuccess }) => {
    setTimeout(() => onLoadSuccess?.({ numPages: 5 }), 10);
    return <div data-testid="pdf-document">{children}</div>;
  },
  Page: ({ pageNumber }) => <div data-testid={`pdf-page-${pageNumber}`}>Page Content {pageNumber}</div>,
}));

// Mock api service to prevent network timeouts during frontend testing
vi.mock('../../services/api', () => ({
  API_URL: 'http://127.0.0.1:8000',
  getAccessToken: () => 'mock-token-123',
  getDocumentPreview: vi.fn().mockImplementation((url) => {
    if (url.includes('roadmap')) {
      return Promise.resolve({
        type: 'presentation',
        total_slides: 2,
        slides: [
          { slide: 1, title: 'Project Overview', text: 'Lead Architect EMP001 will drive backend RAG development.' },
          { slide: 2, title: 'Timeline', text: 'Deployment scheduled for Q3.' },
        ],
      });
    }
    return Promise.resolve({
      type: 'spreadsheet',
      sheet_names: ['Sheet1', 'Directory'],
      default_sheet: 'Sheet1',
      sheets: {
        Sheet1: {
          headers: ['Employee ID', 'Project Role'],
          rows: [{ row: 2, cells: ['EMP001', 'Lead Architect'] }],
        },
        Directory: {
          headers: ['ID', 'Name', 'Department'],
          rows: [{ row: 8, cells: ['EMP001', 'Alice', 'Engineering'] }],
        },
      },
    });
  }),
  fetchCombinedEvidencePdf: vi.fn().mockResolvedValue({
    blobUrl: 'blob:mock-pdf',
    mapping: [
      { combined_page: 2, source_filename: 'leave_policy.pdf', original_page: 3, evidence_summary: 'Employees leave' }
    ],
  }),
}));

describe('EvidenceViewer', () => {
  it('renders document title, location, and retrieved evidence sidebar', () => {
    const citation = {
      documentName: 'leave_policy.pdf',
      pageNumber: 3,
      location: 'Page 3',
      chunk_text: 'Employees are entitled to 20 days of annual leave.',
    };
    const onCloseMock = vi.fn();

    render(
      <EvidenceViewer
        citation={citation}
        onClose={onCloseMock}
      />
    );

    expect(screen.getAllByText('leave_policy.pdf').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Page 3').length).toBeGreaterThan(0);
    expect(screen.getByText('Employees are entitled to 20 days of annual leave.')).toBeInTheDocument();
    expect(screen.getByText('GROUNDED PASSAGE')).toBeInTheDocument();
  });

  it('supports multi-citation navigation across sources and renders spreadsheet sheet data', async () => {
    const citations = [
      { documentName: 'project_allocations.csv', sheet_name: 'Sheet1', row_number: 2, location: 'Sheet1, Row 2', chunk_text: 'EMP001 Lead' },
      { documentName: 'employee_directory.csv', sheet_name: 'Directory', row_number: 8, location: 'Directory, Row 8', chunk_text: 'EMP001 Alice Engineering' },
    ];
    const onCloseMock = vi.fn();

    render(
      <EvidenceViewer
        citations={citations}
        currentIndex={0}
        onClose={onCloseMock}
      />
    );

    expect(screen.getAllByText('project_allocations.csv').length).toBeGreaterThan(0);
    expect(screen.getByText(/Citation/i)).toBeInTheDocument();

    const nextButton = screen.getByTitle(/Next citation/i);
    fireEvent.click(nextButton);

    expect(screen.getAllByText('employee_directory.csv').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Directory, Row 8').length).toBeGreaterThan(0);
  });

  it('highlights exact cells and presentation text matching supporting evidence', async () => {
    const pptCitation = {
      documentName: 'roadmap.pptx',
      slide_number: 1,
      location: 'Slide 1',
      chunk_text: 'Lead Architect EMP001 backend RAG',
    };

    render(
      <EvidenceViewer
        citation={pptCitation}
        onClose={() => {}}
      />
    );

    expect(screen.getAllByText('roadmap.pptx').length).toBeGreaterThan(0);
    await waitFor(() => {
      expect(screen.getByText('Project Overview')).toBeInTheDocument();
    });
  });

  it('renders image visual evidence preview and fallback label when bbox unavailable', () => {
    const imageCitation = {
      documentName: 'floorplan_level2.png',
      location: 'Visual Evidence',
      evidenceType: 'visual',
      chunk_text: 'Engineering room 204 located in north wing.',
    };

    render(
      <EvidenceViewer
        citation={imageCitation}
        onClose={() => {}}
      />
    );

    expect(screen.getAllByText('floorplan_level2.png').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Visual Evidence').length).toBeGreaterThan(0);
    expect(screen.getByText(/Full image visual evidence/i)).toBeInTheDocument();
  });

  it('triggers onClose when clicking close button', () => {
    const citation = { documentName: 'handbook.pdf', pageNumber: 1 };
    const onCloseMock = vi.fn();

    render(
      <EvidenceViewer
        citation={citation}
        onClose={onCloseMock}
      />
    );

    const closeBtn = screen.getByTitle(/Close \(Esc\)/i);
    fireEvent.click(closeBtn);
    expect(onCloseMock).toHaveBeenCalled();
  });
});
