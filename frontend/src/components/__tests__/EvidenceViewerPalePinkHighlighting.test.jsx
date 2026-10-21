import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { describe, it, expect, vi } from 'vitest';
import EvidenceViewer from '../EvidenceViewer';

// Mock react-pdf since PDF canvas rendering requires full browser canvas backend
vi.mock('react-pdf', () => ({
  pdfjs: { GlobalWorkerOptions: { workerSrc: '' } },
  Document: ({ children, onLoadSuccess }) => {
    onLoadSuccess?.({ numPages: 3 });
    return <div data-testid="pdf-document">{children}</div>;
  },
  Page: ({ pageNumber, scale }) => (
    <div
      data-testid={`pdf-page-${pageNumber}`}
      style={{ width: `${800 * scale}px`, height: `${1100 * scale}px` }}
    >
      Mock Canvas for Combined Page {pageNumber}
    </div>
  ),
}));

// Mock api service
vi.mock('../../services/api', () => ({
  API_URL: 'http://127.0.0.1:8000',
  getAccessToken: () => 'mock-token-xyz',
  getDocumentPreview: vi.fn().mockResolvedValue({
    type: 'document',
    content: 'Full document preview fallback text.',
  }),
  fetchCombinedEvidencePdf: vi.fn().mockResolvedValue({
    blobUrl: 'blob:mock-combined-evidence-pdf',
    mapping: [
      {
        combined_page: 1,
        source_filename: 'Evidence Index',
        original_page: 0,
        evidence_summary: 'Overview of all cited evidence in this answer',
      },
      {
        combined_page: 2,
        source_filename: 'leave__policy.pdf',
        original_page: 2,
        evidence_summary: 'Annual leave entitlement of 25 days per calendar year',
      },
      {
        combined_page: 3,
        source_filename: 'security policy.pdf',
        original_page: 5,
        evidence_summary: 'Clean desk and workstation locking policy',
      },
    ],
  }),
}));

describe('EvidenceViewer - Full-Page Pale-Pink PDF Evidence Viewer', () => {
  const multiCitations = [
    {
      citation_num: 1,
      documentName: 'leave__policy.pdf',
      pageNumber: 2,
      location: 'Page 2',
      chunk_text: 'Annual leave entitlement of 25 days per calendar year.',
      preview: 'Annual leave entitlement of 25 days per calendar year.',
    },
    {
      citation_num: 2,
      documentName: 'security policy.pdf',
      pageNumber: 5,
      location: 'Page 5',
      chunk_text: 'Clean desk and workstation locking policy must be followed at all times.',
      preview: 'Clean desk and workstation locking policy must be followed at all times.',
    },
  ];

  it('renders multi-page vertical scrollable PDF container with evidence index mapping', async () => {
    render(
      <EvidenceViewer
        citations={multiCitations}
        currentIndex={0}
        question="What is the leave entitlement and workstation security policy?"
        onClose={vi.fn()}
      />
    );

    // Wait for PDF document and mapping to load
    await waitFor(() => {
      expect(screen.getByTestId('pdf-document')).toBeInTheDocument();
      expect(screen.getByText(/Evidence Verification Index/i)).toBeInTheDocument();
    });

    // Check multi-page scroll container exists
    const scrollContainer = screen.getByTestId('pdf-multi-page-scroll');
    expect(scrollContainer).toBeInTheDocument();

    // Verify all combined pages are rendered (Page 1: Index, Page 2: Leave policy, Page 3: Security policy)
    expect(screen.getByTestId('pdf-page-1')).toBeInTheDocument();
    expect(screen.getByTestId('pdf-page-2')).toBeInTheDocument();
    expect(screen.getByTestId('pdf-page-3')).toBeInTheDocument();
  });

  it('displays traceability metadata distinguishing combined page and original page', async () => {
    render(
      <EvidenceViewer
        citations={multiCitations}
        currentIndex={0}
        question="What is the leave entitlement?"
        onClose={vi.fn()}
      />
    );

    await waitFor(() => {
      expect(screen.getByText(/Evidence Verification Index/i)).toBeInTheDocument();
    });

    // Check combined page banner strings
    expect(screen.getAllByText(/Combined page 1 of 3/i).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/Combined page 2 of 3/i).length).toBeGreaterThan(0);
    expect(screen.getAllByText(/Combined page 3 of 3/i).length).toBeGreaterThan(0);

    // Check source files are displayed in traceability banners
    const sourceElements = screen.getAllByText(/leave__policy\.pdf/i);
    expect(sourceElements.length).toBeGreaterThan(0);
  });

  it('uses subtle pale-pink color scheme (#F8DDE6) and avoids bright yellow', async () => {
    const { container } = render(
      <EvidenceViewer
        citations={multiCitations}
        currentIndex={0}
        question="What is the policy?"
        onClose={vi.fn()}
      />
    );

    await waitFor(() => {
      expect(screen.getByText(/Evidence Verification Index/i)).toBeInTheDocument();
    });

    const html = container.innerHTML;
    // Must contain pale pink hex codes (#F8DDE6 or #F4A7BB or pink-300 / pink-500)
    expect(html).toMatch(/#F8DDE6|#F4A7BB|F8DDE6|F4A7BB|pink-/i);
    // Must NOT contain bright yellow highlight classes
    expect(html).not.toContain('bg-yellow-');
    expect(html).not.toContain('#FFFF00');
  });

  it('supports zoom controls (zoom in, zoom out, fit to width)', async () => {
    render(
      <EvidenceViewer
        citations={multiCitations}
        currentIndex={0}
        question="What is the leave entitlement?"
        onClose={vi.fn()}
      />
    );

    await waitFor(() => {
      expect(screen.getByTestId('pdf-document')).toBeInTheDocument();
    });

    // Zoom controls buttons
    const zoomInBtn = screen.getByTitle('Zoom in');
    const zoomOutBtn = screen.getByTitle('Zoom out');
    const fitWidthBtn = screen.getByTitle('Fit to Width');

    expect(zoomInBtn).toBeInTheDocument();
    expect(zoomOutBtn).toBeInTheDocument();
    expect(fitWidthBtn).toBeInTheDocument();

    // Initial scale is 100%
    expect(screen.getByText('100%')).toBeInTheDocument();

    // Click zoom in -> 125%
    fireEvent.click(zoomInBtn);
    expect(screen.getByText('125%')).toBeInTheDocument();

    // Click zoom out -> 100%
    fireEvent.click(zoomOutBtn);
    expect(screen.getByText('100%')).toBeInTheDocument();

    // Click zoom in then fit to width
    fireEvent.click(zoomInBtn);
    expect(screen.getByText('125%')).toBeInTheDocument();
    fireEvent.click(fitWidthBtn);
    expect(screen.getByText('100%')).toBeInTheDocument();
  });

  it('switches between multiple citations and updates active citation view', async () => {
    render(
      <EvidenceViewer
        citations={multiCitations}
        currentIndex={0}
        question="Multi question"
        onClose={vi.fn()}
      />
    );

    // Initial citation is 1 of 2
    expect(screen.getByText(/Citation/i)).toBeInTheDocument();
    expect(screen.getByText('1')).toBeInTheDocument();

    // Click Next citation button
    const nextBtn = screen.getByTitle('Next citation');
    fireEvent.click(nextBtn);

    // Now citation 2 is active
    expect(screen.getByText('2')).toBeInTheDocument();
    // Security policy title is displayed in active header
    expect(screen.getAllByTitle('security policy.pdf').length).toBeGreaterThan(0);
    expect(screen.getAllByText(/security policy\.pdf/i).length).toBeGreaterThan(0);
  });
});
