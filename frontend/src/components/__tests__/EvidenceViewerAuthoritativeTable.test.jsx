import { render, screen, waitFor } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import EvidenceViewer from '../EvidenceViewer';
import CitationCard from '../CitationCard';
import { getDocumentPreview } from '../../services/api';
import { detectSourceType, getLocationLabel, getEvidenceRows } from '../../utils/citationUtils';

// What these tests pin down is that the citation cards, the evidence panel and the
// spreadsheet preview are all driven by the same authoritative record evidence: the
// rows the record engine filtered. A roster of allocation rows cites only the
// workbook it was filtered from, so every surface must land on that workbook and on
// exactly those rows.
vi.mock('react-pdf', () => ({
  pdfjs: { GlobalWorkerOptions: { workerSrc: '' } },
  Document: ({ children }) => <div data-testid="pdf-document">{children}</div>,
  Page: ({ pageNumber }) => <div>Page Content {pageNumber}</div>,
}));

vi.mock('../../services/api', () => ({
  API_URL: 'http://127.0.0.1:8000',
  getAccessToken: () => 'mock-token-123',
  getDocumentPreview: vi.fn(),
}));

const HEADERS = ['Employee ID', 'Project ID', 'Project Name', 'Reporting Manager'];
const SHEET = {
  headers: HEADERS,
  rows: [
    { row: 2, cells: ['EMP001', 'PRJ001', 'Project Atlas', ''] },
    // EMP021's own record: the manager the roster is about, not one of its rows.
    { row: 22, cells: ['EMP021', 'PRJ002', 'Project Orion', 'EMP001'] },
    { row: 23, cells: ['EMP022', 'PRJ002', 'Project Orion', 'EMP021'] },
    { row: 24, cells: ['EMP023', 'PRJ002', 'Project Orion', 'EMP021'] },
  ],
};

const ROSTER_ROWS = [23, 24];

const recordText = (row) =>
  HEADERS
    .map((header, index) => `${header}: ${SHEET.rows.find((entry) => entry.row === row).cells[index]}`)
    .join('\n');

// The citation set the record engine returns for a roster answer: one note that
// renders the filtered rows, the rows themselves, and the sheet they came from.
const authoritativeCitations = [
  {
    documentName: 'project_allocation.xlsx',
    filename: 'project_allocation.xlsx',
    source_type: 'data',
    sheet_name: 'Sheet1',
    row_number: undefined,
    row_numbers: ROSTER_ROWS,
    location: `Sheet Sheet1, rows ${ROSTER_ROWS.join(', ')}`,
    chunk_text: ROSTER_ROWS.map(recordText).join('\n'),
    metadata: { doc_type: 'table_join', requirement: 'structured', sheet: 'Sheet1', row_numbers: ROSTER_ROWS },
  },
  ...ROSTER_ROWS.map((row) => ({
    documentName: 'project_allocation.xlsx',
    filename: 'project_allocation.xlsx',
    source_type: 'data',
    sheet_name: 'Sheet1',
    row_number: row,
    row_numbers: [row],
    location: `Sheet Sheet1, row ${row}`,
    chunk_text: recordText(row),
    metadata: { doc_type: 'table_row', requirement: 'structured', sheet: 'Sheet1', row },
  })),
];

const markedRows = (container) =>
  Array.from(container.querySelectorAll('tr[data-evidence-row]')).map((tr) =>
    tr.querySelector('td span').textContent.trim()
  );

beforeEach(() => {
  vi.mocked(getDocumentPreview).mockReset();
  vi.mocked(getDocumentPreview).mockResolvedValue({
    type: 'spreadsheet',
    sheet_names: ['Sheet1'],
    default_sheet: 'Sheet1',
    sheets: { Sheet1: SHEET },
  });
});

describe('authoritative table evidence', () => {
  it('every citation of a roster answer names the workbook its rows were filtered from', () => {
    for (const citation of authoritativeCitations) {
      expect(citation.documentName).toBe('project_allocation.xlsx');
      expect(detectSourceType(citation)).toBe('spreadsheet');
      expect(getLocationLabel(citation)).toMatch(/Sheet1/);
    }
  });

  it('the joined-row citation and the row citations point at the same rows', () => {
    const union = authoritativeCitations
      .slice(1)
      .flatMap((citation) => getEvidenceRows(citation))
      .sort();
    expect(getEvidenceRows(authoritativeCitations[0]).sort()).toEqual(union);
  });

  it('the preview marks the filtered rows and not the manager\'s own record', async () => {
    const { container } = render(
      <EvidenceViewer
        citations={authoritativeCitations}
        citation={authoritativeCitations[0]}
        currentIndex={0}
        onClose={() => {}}
      />
    );

    await waitFor(() => expect(markedRows(container)).toEqual(['23', '24']));
    expect(screen.queryByText(/Sprint/)).not.toBeInTheDocument();
  });

  it('a row citation opens the same workbook on its own row', async () => {
    const { container } = render(
      <EvidenceViewer
        citations={authoritativeCitations}
        citation={authoritativeCitations[1]}
        currentIndex={1}
        onClose={() => {}}
      />
    );

    await waitFor(() => expect(markedRows(container)).toEqual(['23']));
  });

  it('a citation card shows the document and the row locator of its record', () => {
    render(
      <CitationCard
        citation={authoritativeCitations[0]}
        index={0}
        allCitations={authoritativeCitations}
        onOpen={() => {}}
      />
    );

    expect(screen.getByText('project_allocation.xlsx')).toBeInTheDocument();
    expect(screen.getByText(/rows 23, 24/)).toBeInTheDocument();
  });
});
