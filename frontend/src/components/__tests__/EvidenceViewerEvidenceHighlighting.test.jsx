import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import EvidenceViewer from '../EvidenceViewer';
import { getDocumentPreview } from '../../services/api';

// Spreadsheet highlighting is what these tests cover, so the preview payload is the
// one the tests name and nothing else is fetched. PDF canvas rendering needs a
// browser canvas backend and is mocked out as in the viewer's other tests.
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

const HEADERS = ['Employee ID', 'Project ID', 'Project Name', 'Project Role', 'Allocation (%)', 'Reporting Manager'];

// Rows 22-24 are three different employees that share a project, an allocation value
// and a reporting manager, so any of those values alone says nothing about which
// record an answer is about.
const ALLOCATION_SHEET = {
  headers: HEADERS,
  rows: [
    { row: 2, cells: ['EMP001', 'PRJ001', 'Project Atlas', 'Principal Architect', '20', ''] },
    { row: 22, cells: ['EMP021', 'PRJ002', 'Project Orion', 'Cloud Architect', '40', 'EMP001'] },
    { row: 23, cells: ['EMP022', 'PRJ002', 'Project Orion', 'Backend Engineer', '30', 'EMP001'] },
    { row: 24, cells: ['EMP023', 'PRJ002', 'Project Orion', 'QA Analyst', '40', 'EMP001'] },
    { row: 30, cells: ['EMP034', 'PRJ009', 'Project Virgo', 'Data Engineer', '25', 'EMP007'] },
  ],
};

const previewFor = (sheetName, sheet, extra = {}) => ({
  type: 'spreadsheet',
  sheet_names: [sheetName],
  default_sheet: sheetName,
  sheets: { [sheetName]: sheet },
  ...extra,
});

const allocationPreview = () => previewFor('Sheet1', ALLOCATION_SHEET);

const record = (row, sheet = 'Sheet1') =>
  [
    `Employee ID: ${ALLOCATION_SHEET.rows.find((r) => r.row === row).cells[0]}`,
    `Project ID: ${ALLOCATION_SHEET.rows.find((r) => r.row === row).cells[1]}`,
    `Project Name: ${ALLOCATION_SHEET.rows.find((r) => r.row === row).cells[2]}`,
    `Project Role: ${ALLOCATION_SHEET.rows.find((r) => r.row === row).cells[3]}`,
    `Allocation (%): ${ALLOCATION_SHEET.rows.find((r) => r.row === row).cells[4]}`,
    `Reporting Manager: ${ALLOCATION_SHEET.rows.find((r) => r.row === row).cells[5]}`,
  ].join('\n');

const citationFor = (row, overrides = {}) => ({
  documentName: 'project_allocation.xlsx',
  filename: 'project_allocation.xlsx',
  source_type: 'data',
  sheet_name: 'Sheet1',
  row_number: row,
  row_numbers: [row],
  location: `Sheet Sheet1, row ${row}`,
  chunk_text: record(row),
  metadata: { doc_type: 'table_row', sheet: 'Sheet1', row },
  ...overrides,
});

const markedRows = (container) =>
  Array.from(container.querySelectorAll('tr[data-evidence-row]')).map((tr) =>
    tr.querySelector('td span').textContent.trim()
  );

const markedCellsIn = (container, row) =>
  Array.from(
    container.querySelectorAll(`tr[data-evidence-row] td[data-evidence-cell]`)
  )
    .filter((td) => td.closest('tr').querySelector('td span').textContent.trim() === String(row))
    .map((td) => td.textContent.trim());

const unmarkedRowCells = (container) =>
  Array.from(
    container.querySelectorAll('tr:not([data-evidence-row]) td[data-evidence-cell]')
  ).map((td) => td.textContent.trim());

beforeEach(() => {
  vi.mocked(getDocumentPreview).mockReset();
  vi.mocked(getDocumentPreview).mockResolvedValue(allocationPreview());
});

describe('spreadsheet evidence highlighting', () => {
  it('marks only the cited row of a single-record answer', async () => {
    const { container } = render(
      <EvidenceViewer citation={citationFor(22)} onClose={() => {}} />
    );

    await waitFor(() => expect(markedRows(container)).toEqual(['22']));
    expect(unmarkedRowCells(container)).toEqual([]);
    expect(markedCellsIn(container, 22)).toEqual(
      expect.arrayContaining(['EMP021', 'Project Orion', 'Cloud Architect'])
    );
  });

  it('marks every cited row when several records support the answer', async () => {
    const citation = citationFor(22, { row_number: undefined, row_numbers: [22, 24] });

    const { container } = render(<EvidenceViewer citation={citation} onClose={() => {}} />);

    await waitFor(() => expect(markedRows(container)).toEqual(['22', '24']));
    expect(unmarkedRowCells(container)).toEqual([]);
  });

  it('does not mark adjacent rows that share the cited project id', async () => {
    const { container } = render(
      <EvidenceViewer citation={citationFor(22)} onClose={() => {}} />
    );

    await waitFor(() => expect(markedRows(container)).toEqual(['22']));
    const otherRows = Array.from(container.querySelectorAll('tbody tr')).filter(
      (tr) => !tr.hasAttribute('data-evidence-row')
    );
    const shared = otherRows.flatMap((tr) =>
      Array.from(tr.querySelectorAll('td')).map((td) => td.textContent.trim())
    );
    // Rows 23 and 24 really do carry the same project, allocation and manager.
    expect(shared).toEqual(expect.arrayContaining(['PRJ002', 'Project Orion', 'EMP001']));
    expect(unmarkedRowCells(container)).toEqual([]);
  });

  it('does not mark rows merely because the citation text quotes the whole table', async () => {
    // A joined-evidence citation pastes several rows into its text. Row 23's
    // values genuinely appear in that text, but the citation's locator names
    // row 22 only, and quoting a value is not evidence that its row was cited.
    const citation = citationFor(22, {
      chunk_text: `${record(22)}\n${record(23)}\n${record(24)}`,
    });

    const { container } = render(<EvidenceViewer citation={citation} onClose={() => {}} />);

    await waitFor(() => expect(markedRows(container)).toEqual(['22']));
    expect(unmarkedRowCells(container)).toEqual([]);
  });

  it('does not mark a row that only carries the cited employee as reporting manager', async () => {
    const { container } = render(
      <EvidenceViewer citation={citationFor(2)} onClose={() => {}} />
    );

    await waitFor(() => expect(markedRows(container)).toEqual(['2']));
    expect(unmarkedRowCells(container)).toEqual([]);
    expect(markedCellsIn(container, 2)).toEqual(expect.arrayContaining(['EMP001', 'Project Atlas']));
  });

  it('quotes only the cells the answer names when the citation reports them', async () => {
    const citation = citationFor(22, {
      highlight_cells: [{ row: 22, column: 'Project Name', value: 'Project Orion' }],
      highlight_rows: [22],
    });

    const { container } = render(<EvidenceViewer citation={citation} onClose={() => {}} />);

    await waitFor(() => expect(markedRows(container)).toEqual(['22']));
    expect(markedCellsIn(container, 22)).toEqual(['Project Orion']);
  });

  it('marks nothing while a second citation is still loading, then only its own row', async () => {
    let resolveSecond;
    vi.mocked(getDocumentPreview)
      .mockResolvedValueOnce(
        previewFor('Roster', {
          headers: ['Employee ID', 'Project Name'],
          rows: [{ row: 5, cells: ['EMP005', 'Project Vega'] }],
        })
      )
      .mockImplementationOnce(
        () =>
          new Promise((resolve) => {
            resolveSecond = resolve;
          })
      );

    const citations = [
      {
        documentName: 'roster.csv',
        filename: 'roster.csv',
        sheet_name: 'Roster',
        row_number: 5,
        location: 'Roster, Row 5',
        chunk_text: 'Employee ID: EMP005, Project Name: Project Vega',
      },
      citationFor(22),
    ];

    const { container } = render(
      <EvidenceViewer citations={citations} currentIndex={0} onClose={() => {}} />
    );

    await waitFor(() => expect(markedRows(container)).toEqual(['5']));

    fireEvent.click(screen.getByTitle(/Next citation/i));

    await waitFor(() =>
      expect(container.querySelectorAll('tbody tr[data-evidence-row]')).toHaveLength(0)
    );
    expect(container.querySelectorAll('tbody tr')).toHaveLength(0);

    resolveSecond(allocationPreview());
    await waitFor(() => expect(markedRows(container)).toEqual(['22']));
    expect(unmarkedRowCells(container)).toEqual([]);
  });

  it('clears highlighting when the sheet on screen is not the cited one', async () => {
    vi.mocked(getDocumentPreview).mockResolvedValue({
      type: 'spreadsheet',
      sheet_names: ['Sheet1', 'Summary'],
      default_sheet: 'Sheet1',
      sheets: {
        Sheet1: ALLOCATION_SHEET,
        Summary: { headers: ['Project Name', 'Headcount'], rows: [{ row: 2, cells: ['Project Orion', '3'] }] },
      },
    });

    const { container } = render(
      <EvidenceViewer citation={citationFor(22)} onClose={() => {}} />
    );

    await waitFor(() => expect(markedRows(container)).toEqual(['22']));

    fireEvent.click(screen.getByRole('button', { name: 'Summary' }));
    await waitFor(() => expect(markedRows(container)).toEqual([]));
    expect(unmarkedRowCells(container)).toEqual([]);

    fireEvent.click(screen.getByRole('button', { name: 'Sheet1' }));
    await waitFor(() => expect(markedRows(container)).toEqual(['22']));
  });

  it('marks the uniquely matching row when the citation carries no locator', async () => {
    const citation = citationFor(22, { row_number: undefined, row_numbers: [], location: null, sheet_name: undefined, metadata: {} });
    citation.chunk_text = 'EMP023 QA Analyst';

    const { container } = render(<EvidenceViewer citation={citation} onClose={() => {}} />);

    await waitFor(() => expect(markedRows(container)).toEqual(['24']));
    expect(unmarkedRowCells(container)).toEqual([]);
  });

  it('marks exactly the rows the answer contract kept for this source', async () => {
    // The contract is the record engine's own filtered result: rows 22 and 24 are
    // the answer, row 23 was filtered out. The citation card points at one of the
    // kept rows, so the preview must agree with the whole kept set, not one row.
    const kept = ALLOCATION_SHEET.rows
      .filter((r) => ['EMP021', 'EMP023'].includes(r.cells[0]))
      .map((r) => r.row);
    const contract = {
      authoritative: true,
      rows_by_source: { 'project_allocation.xlsx': kept },
      predicates: [
        { source: 'project_allocation.xlsx', column: 'Project Name', operator: '=', value: 'Project Orion', row_numbers: kept },
      ],
    };

    const { container } = render(
      <EvidenceViewer citation={citationFor(22)} evidenceContract={contract} onClose={() => {}} />
    );

    await waitFor(() => expect(markedRows(container)).toEqual(kept.map(String)));
    expect(unmarkedRowCells(container)).toEqual([]);
    expect(screen.getByTitle('Project Name = Project Orion')).toBeInTheDocument();
  });

  it('marks nothing for a source the contract does not cover', async () => {
    // A prose citation of the same answer cites no filtered row, so painting the
    // table it merely resembles would misreport provenance.
    const contract = { rows_by_source: { 'employee_directory.xlsx': [22] } };

    const { container } = render(
      <EvidenceViewer
        citation={citationFor(22, { row_number: undefined, row_numbers: [], metadata: {}, chunk_text: '' })}
        evidenceContract={contract}
        onClose={() => {}}
      />
    );

    await waitFor(() => expect(container.querySelectorAll('tbody tr')).toHaveLength(ALLOCATION_SHEET.rows.length));
    expect(markedRows(container)).toEqual([]);
    expect(unmarkedRowCells(container)).toEqual([]);
  });

  it('marks nothing when rows without a locator match the evidence equally', async () => {
    vi.mocked(getDocumentPreview).mockResolvedValue(
      previewFor('Sheet1', {
        headers: ['Employee ID', 'Project ID', 'Project Name', 'Project Role', 'Allocation (%)'],
        rows: [
          { row: 23, cells: ['EMP022', 'PRJ002', 'Project Orion', 'Backend Engineer', '30'] },
          { row: 24, cells: ['EMP023', 'PRJ002', 'Project Orion', 'Backend Engineer', '30'] },
        ],
      })
    );

    const citation = citationFor(22, {
      row_number: undefined,
      row_numbers: [],
      location: null,
      sheet_name: undefined,
      metadata: {},
      chunk_text: 'PRJ002 Project Orion Backend Engineer 30',
    });

    const { container } = render(<EvidenceViewer citation={citation} onClose={() => {}} />);

    await waitFor(() => expect(container.querySelectorAll('tbody tr')).toHaveLength(2));
    expect(markedRows(container)).toEqual([]);
    expect(unmarkedRowCells(container)).toEqual([]);
  });
});
