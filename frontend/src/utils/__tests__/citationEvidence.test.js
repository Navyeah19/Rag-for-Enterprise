import { describe, it, expect } from 'vitest';
import {
  getEvidenceRows,
  getEvidenceColumns,
  getContractRows,
  getAppliedPredicates,
} from '../citationUtils';

describe('getEvidenceRows', () => {
  it('returns the single cited row', () => {
    expect(getEvidenceRows({ row_number: 22 })).toEqual([22]);
  });

  it('returns every cited row when several records support the answer', () => {
    expect(getEvidenceRows({ row_numbers: [30, 22, 26] })).toEqual([22, 26, 30]);
  });

  it('reads the locator from chunk metadata when the citation itself has none', () => {
    expect(getEvidenceRows({ metadata: { row: 7, row_numbers: [7, 9] } })).toEqual([7, 9]);
  });

  it('keeps only rows the filtered evidence also supports', () => {
    expect(getEvidenceRows({ row_numbers: [22, 26], highlight_rows: [26] })).toEqual([26]);
  });

  it('uses filtered rows when the citation carries no locator', () => {
    expect(getEvidenceRows({ highlight_rows: [12, 5] })).toEqual([5, 12]);
  });

  it('falls back to the locator when the filtered evidence names other rows', () => {
    expect(getEvidenceRows({ row_number: 22, highlight_rows: [40] })).toEqual([22]);
  });

  it('takes cell provenance as a row locator', () => {
    expect(getEvidenceRows({ highlight_cells: [{ row: 4, column: 'Name' }] })).toEqual([4]);
  });

  it('returns nothing when the citation carries no locator', () => {
    expect(getEvidenceRows({ chunk_text: 'EMP021 Project Orion' })).toEqual([]);
    expect(getEvidenceRows({ row_number: null, row_numbers: [], metadata: {} })).toEqual([]);
    expect(getEvidenceRows(undefined)).toEqual([]);
  });

  it('accepts numeric strings and ignores unusable values', () => {
    expect(getEvidenceRows({ row_number: '22', row_numbers: ['26', 0, -3, 'x'] })).toEqual([22, 26]);
  });

  it('deduplicates rows named by more than one field', () => {
    expect(getEvidenceRows({ row_number: 22, row_numbers: [22], highlight_rows: [22] })).toEqual([22]);
  });
});

describe('getContractRows', () => {
  const contract = {
    rows_by_source: {
      'project_allocation.xlsx': [24, 23, 26, 23],
      'data/employee_directory.xlsx': [9],
    },
  };

  it('reads the filtered rows for the citation source, sorted and de-duplicated', () => {
    expect(getContractRows({ documentName: 'project_allocation.xlsx' }, contract)).toEqual([23, 24, 26]);
  });

  it('matches a source the answer stored with its directory attached', () => {
    expect(getContractRows({ filename: '/kb/data/employee_directory.xlsx' }, contract)).toEqual([9]);
  });

  it('ignores the document name casing, which the preview endpoint also strips', () => {
    expect(getContractRows({ documentName: 'Project_Allocation.XLSX' }, contract)).toEqual([23, 24, 26]);
  });

  it('names nothing for a source the contract does not cover', () => {
    expect(getContractRows({ documentName: 'sprint_minutes.pdf' }, contract)).toEqual([]);
    expect(getContractRows({ documentName: 'project_allocation.xlsx' }, null)).toEqual([]);
    expect(getContractRows(undefined, contract)).toEqual([]);
  });
});

describe('getEvidenceRows with the answer contract', () => {
  const contract = {
    rows_by_source: { 'project_allocation.xlsx': [23, 24, 25, 26] },
  };

  it('shows every row the answer was built from when the citation names only one', () => {
    expect(getEvidenceRows({ documentName: 'project_allocation.xlsx', row_number: 23 }, contract))
      .toEqual([23, 24, 25, 26]);
  });

  it('locates rows from the contract when the citation carries no locator', () => {
    expect(getEvidenceRows({ documentName: 'project_allocation.xlsx', chunk_text: 'EMP021' }, contract))
      .toEqual([23, 24, 25, 26]);
  });

  it('keeps the citation locator for a source the contract does not describe', () => {
    expect(getEvidenceRows({ documentName: 'other.xlsx', row_numbers: [4, 2] }, contract)).toEqual([2, 4]);
  });

  it('behaves exactly as before when there is no contract', () => {
    expect(getEvidenceRows({ row_numbers: [22, 26], highlight_rows: [26] }, null)).toEqual([26]);
  });
});

describe('getAppliedPredicates', () => {
  const contract = {
    predicates: [
      { source: 'project_allocation.xlsx', column: 'Reporting Manager', operator: '=', value: 'EMP021', row_numbers: [23, 24] },
      { source: 'employee_directory.xlsx', column: 'Department', operator: '=', value: 'Platform', row_numbers: [9] },
      { source: '', column: 'Salary', operator: '>=', value: 90000, row_numbers: [] },
    ],
  };

  it('returns only the predicates executed over this citation source', () => {
    expect(getAppliedPredicates({ documentName: 'project_allocation.xlsx' }, contract)).toEqual([
      { column: 'Reporting Manager', operator: '=', value: 'EMP021', rows: [23, 24] },
    ]);
  });

  it('omits a predicate that names no source, since it is not this file\'s', () => {
    expect(getAppliedPredicates({ documentName: 'anything.xlsx' }, contract)).toEqual([]);
  });

  it('reports nothing for a citation that names no file', () => {
    expect(getAppliedPredicates({ chunk_text: 'row' }, contract)).toEqual([]);
  });

  it('reports nothing without a contract', () => {
    expect(getAppliedPredicates({ documentName: 'a.xlsx' }, null)).toEqual([]);
    expect(getAppliedPredicates({ documentName: 'a.xlsx' }, { predicates: [] })).toEqual([]);
  });
});

describe('getEvidenceColumns', () => {
  it('returns the quoted columns of a cited row', () => {
    const citation = {
      highlight_cells: [
        { row: 22, column: 'Project Name', value: 'Project Orion' },
        { row: 22, column: 'Project Role', value: 'Cloud Architect' },
        { row: 26, column: 'Project Name', value: 'Project Orion' },
      ],
    };
    expect(getEvidenceColumns(citation, 22)).toEqual(['Project Name', 'Project Role']);
    expect(getEvidenceColumns(citation, 26)).toEqual(['Project Name']);
  });

  it('returns nothing when the citation does not quote cells', () => {
    expect(getEvidenceColumns({ highlight_cells: [] }, 22)).toEqual([]);
    expect(getEvidenceColumns({}, 22)).toEqual([]);
  });
});
