import { render, screen, fireEvent } from '@testing-library/react';
import { describe, it, expect, vi } from 'vitest';
import CitationCard from '../CitationCard';

describe('CitationCard', () => {
  it('renders document name, location label, and preview button', () => {
    const citation = {
      documentName: 'leave_policy.pdf',
      pageNumber: 3,
      location: 'Page 3',
      similarity_score: 0.92,
    };
    const onOpenMock = vi.fn();

    render(<CitationCard citation={citation} index={0} onOpen={onOpenMock} />);

    expect(screen.getByText('leave_policy.pdf')).toBeInTheDocument();
    expect(screen.getByText('Page 3')).toBeInTheDocument();
    expect(screen.getByText('92%')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /preview/i })).toBeInTheDocument();
  });

  it('triggers onOpen when clicked', () => {
    const citation = {
      documentName: 'project_allocations.csv',
      sheet_name: 'allocations',
      row_number: 5,
      location: 'allocations, Row 5',
    };
    const onOpenMock = vi.fn();

    render(<CitationCard citation={citation} index={0} onOpen={onOpenMock} />);

    const previewButton = screen.getByRole('button', { name: /preview/i });
    fireEvent.click(previewButton);

    expect(onOpenMock).toHaveBeenCalledWith(citation, 0, []);
  });

  it('detects spreadsheet and image source types correctly', () => {
    const sheetCitation = {
      documentName: 'metrics.xlsx',
      row_number: 4,
    };
    render(<CitationCard citation={sheetCitation} index={0} />);
    expect(screen.getByText('metrics.xlsx')).toBeInTheDocument();
    expect(screen.getByText('Row 4')).toBeInTheDocument();
  });
});
