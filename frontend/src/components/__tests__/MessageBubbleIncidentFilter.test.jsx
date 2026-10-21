/**
 * The chat bubble must render exactly the filtered record set it is handed.
 *
 * The structured filter runs server-side; this guards the last hop: the UI is a
 * faithful projection of the returned table, shows its row-level provenance, and
 * never keeps the previous (wider) table's rows when a narrower answer arrives.
 */
import { render, screen } from '@testing-library/react';
import { describe, it, expect, vi } from 'vitest';
import MessageBubble from '../MessageBubble';

vi.mock('../../services/api', () => ({
  API_URL: 'http://127.0.0.1:8000',
  getAccessToken: () => 'mock-token',
}));

const COLUMNS = [
  'Incident ID',
  'Incident Date',
  'Incident Type',
  'Severity',
  'Description',
  'Detection Method',
  'Assigned Team',
  'Status',
  'Resolution Date',
];

const tableMarkdown = (title, rows) => [
  `### ${title}`,
  '',
  `| ${COLUMNS.join(' | ')} |`,
  `|${COLUMNS.map(() => '---').join('|')}|`,
  ...rows.map((row) => `| ${COLUMNS.map((column) => row[column]).join(' | ')} |`),
].join('\n');

const cyberSecurityRows = [
  {
    'Incident ID': 'INC001',
    'Incident Date': '12-Feb-26',
    'Incident Type': 'Suspicious Login',
    Severity: 'High',
    Description: 'Multiple unsuccessful authentication attempts detected',
    'Detection Method': 'SIEM Alert',
    'Assigned Team': 'Cyber Security',
    Status: 'Resolved',
    'Resolution Date': '13-Feb-26',
  },
  {
    'Incident ID': 'INC003',
    'Incident Date': '04-Mar-26',
    'Incident Type': 'Access Violation',
    Severity: 'High',
    Description: 'Unauthorized access attempt detected on an internal service',
    'Detection Method': 'Security Monitoring',
    'Assigned Team': 'Cyber Security',
    Status: 'Investigating',
    'Resolution Date': '—',
  },
  {
    'Incident ID': 'INC004',
    'Incident Date': '16-Mar-26',
    'Incident Type': 'Phishing Attempt',
    Severity: 'Medium',
    Description: 'Suspicious email containing an external link reported',
    'Detection Method': 'Employee Report',
    'Assigned Team': 'Cyber Security',
    Status: 'Resolved',
    'Resolution Date': '17-Mar-26',
  },
];

const cloudEngineeringRows = [
  {
    'Incident ID': 'INC002',
    'Incident Date': '21-Feb-26',
    'Incident Type': 'Infrastructure Alert',
    Severity: 'Medium',
    Description: 'Unusual resource utilization detected',
    'Detection Method': 'Infrastructure Monitoring',
    'Assigned Team': 'Cloud Engineering',
    Status: 'Resolved',
    'Resolution Date': '21-Feb-26',
  },
];

const renderAnswer = (title, rows, citations = []) =>
  render(
    <MessageBubble
      message={{
        role: 'assistant',
        content: tableMarkdown(title, rows),
        citations,
        timestamp: '2026-10-17T09:00:00Z',
      }}
      isLastAssistant
      workspace="enterprise"
      conversationId="conversation-1"
    />
  );

const incidentIdsInTable = () =>
  [...document.querySelectorAll('table tbody tr')].map(
    (row) => row.querySelectorAll('td')[0].textContent.trim()
  );

describe('incident filter result rendering', () => {
  it('renders only the filtered incidents with their statuses', () => {
    renderAnswer(
      'Incident Log where Assigned Team is Cyber Security',
      cyberSecurityRows
    );

    expect(incidentIdsInTable()).toEqual(['INC001', 'INC003', 'INC004']);
    expect(screen.getByText('Investigating')).toBeTruthy();
    expect(screen.getAllByText('Resolved')).toHaveLength(2);
    expect(document.body.textContent).not.toContain('INC002');
    expect(document.body.textContent).not.toContain('INC005');
    expect(screen.getByText('Incident Log where Assigned Team is Cyber Security')).toBeTruthy();
  });

  it('replaces the previous table instead of keeping stale unfiltered rows', () => {
    const { rerender } = render(
      <MessageBubble
        message={{
          role: 'assistant',
          content: tableMarkdown(
            'Incident Log where Assigned Team is Cyber Security',
            cyberSecurityRows
          ),
          citations: [],
          timestamp: '2026-10-17T09:00:00Z',
        }}
        isLastAssistant
        workspace="enterprise"
        conversationId="conversation-1"
      />
    );
    expect(incidentIdsInTable()).toEqual(['INC001', 'INC003', 'INC004']);

    rerender(
      <MessageBubble
        message={{
          role: 'assistant',
          content: tableMarkdown(
            'Incident Log where Assigned Team is Cloud Engineering',
            cloudEngineeringRows
          ),
          citations: [],
          timestamp: '2026-10-17T09:01:00Z',
        }}
        isLastAssistant
        workspace="enterprise"
        conversationId="conversation-1"
      />
    );

    expect(incidentIdsInTable()).toEqual(['INC002']);
    expect(document.body.textContent).not.toContain('INC001');
    expect(document.body.textContent).not.toContain('Cyber Security');
  });

  it('keeps row-level provenance visible for each returned incident', () => {
    renderAnswer(
      'Incident Log where Assigned Team is Cyber Security',
      cyberSecurityRows,
      [
        { documentName: 'incident_log.csv', location: 'Sheet incident_log, row 2' },
        { documentName: 'incident_log.csv', location: 'Sheet incident_log, row 4' },
        { documentName: 'incident_log.csv', location: 'Sheet incident_log, row 5' },
      ]
    );

    expect(screen.getByText('Sources')).toBeTruthy();
    ['row 2', 'row 4', 'row 5'].forEach((row) =>
      expect(document.body.textContent).toContain(row)
    );
    expect(screen.getAllByText('incident_log.csv')).toHaveLength(3);
  });
});
