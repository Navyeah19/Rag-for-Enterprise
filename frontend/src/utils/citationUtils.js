import { API_URL, getAccessToken } from '../services/api';

/**
 * Detect normalized source type from citation metadata or filename extension.
 */
export const detectSourceType = (citation) => {
  const explicit = citation?.source_type || citation?.sourceType || citation?.content_type;
  if (explicit) {
    const norm = String(explicit).toLowerCase();
    if (norm === 'pdf') return 'pdf';
    if (['spreadsheet', 'excel', 'csv', 'table'].includes(norm)) return 'spreadsheet';
    if (['presentation', 'pptx', 'ppt', 'slides'].includes(norm)) return 'presentation';
    if (['document', 'docx', 'doc', 'text', 'markdown', 'txt'].includes(norm)) return 'document';
    if (['image', 'vision', 'photo', 'diagram'].includes(norm)) return 'image';
  }

  const filename = citation?.filename || citation?.documentName || '';
  const ext = filename.split('.').pop()?.toLowerCase();
  if (ext === 'pdf') return 'pdf';
  if (['xlsx', 'xls', 'csv'].includes(ext)) return 'spreadsheet';
  if (['pptx', 'ppt'].includes(ext)) return 'presentation';
  if (['docx', 'doc', 'txt', 'md'].includes(ext)) return 'document';
  if (['png', 'jpg', 'jpeg', 'webp', 'gif', 'svg', 'bmp'].includes(ext)) return 'image';

  return 'other';
};

/**
 * Return human-readable location label (e.g. "Page 3", "Sheet1, Row 12", "Slide 4", "Visual Evidence").
 */
export const getLocationLabel = (citation) => {
  if (citation?.location) return citation.location;

  const type = detectSourceType(citation);
  const page = citation?.pageNumber || citation?.page;
  const sheet = citation?.sheet_name || citation?.sheet;
  const row = citation?.row_number || citation?.row;
  const slide = citation?.slide_number || citation?.slide;
  const section = citation?.section;

  if (type === 'pdf' && page) return `Page ${page}`;
  if (type === 'spreadsheet') {
    if (sheet && row) return `${sheet}, Row ${row}`;
    if (row) return `Row ${row}`;
    if (sheet) return `Sheet: ${sheet}`;
  }
  if (type === 'presentation' && slide) return `Slide ${slide}`;
  if (type === 'image') return 'Visual Evidence';
  if (section) return section;
  if (page) return `Page ${page}`;

  return 'Source Document';
};

/**
 * Normalize a row locator (a number, a numeric string, or a list of either) to numbers.
 */
const numericRows = (value) => {
  const values = Array.isArray(value) ? value : value == null || value === '' ? [] : [value];
  return values.map(Number).filter((number) => Number.isFinite(number) && number > 0);
};

/**
 * The file a citation or contract entry points at, without its directory.
 * The backend keys contract rows by basename, and a preview is resolved the
 * same way, so both sides of the agreement are matched identically.
 */
const sourceBasename = (value) => String(value || '').split(/[/\\]/).pop() || '';

/**
 * The rows the answer's own evidence contract attributes to this citation's
 * source, or an empty list when the contract covers no such source.
 *
 * The contract is built from the structured result that produced the answer, so
 * its per-source rows are the filtered result itself. A citation that reached
 * the panel without a locator of its own therefore does not have to guess a row
 * from matching text: the answer already knows which rows of this file it used.
 */
export const getContractRows = (citation, contract) => {
  const rowsBySource = contract?.rows_by_source;
  if (!rowsBySource || typeof rowsBySource !== 'object') return [];
  const filename = sourceBasename(citation?.filename || citation?.documentName);
  if (!filename) return [];
  const key = Object.keys(rowsBySource).find(
    (source) => sourceBasename(source).toLowerCase() === filename.toLowerCase()
  );
  if (!key) return [];
  return [...new Set(numericRows(rowsBySource[key]))].sort((a, b) => a - b);
};

/**
 * The predicates the record engine executed to build the answer, for this
 * citation's source. Empty means the answer was not built by filtering a table,
 * so the evidence panel shows no filter line rather than an invented one.
 */
export const getAppliedPredicates = (citation, contract) => {
  const predicates = Array.isArray(contract?.predicates) ? contract.predicates : [];
  if (!predicates.length) return [];
  const filename = sourceBasename(citation?.filename || citation?.documentName).toLowerCase();
  if (!filename) return [];
  return predicates
    .filter((predicate) => predicate && sourceBasename(predicate.source).toLowerCase() === filename)
    .map((predicate) => ({
      column: predicate.column || '',
      operator: predicate.operator || '=',
      value: predicate.value ?? '',
      rows: [...new Set(numericRows(predicate.row_numbers))].sort((a, b) => a - b),
    }));
};

/**
 * The spreadsheet rows a citation points at.
 *
 * A structured citation knows the rows it came from, and the answer-side evidence
 * filter knows which of those rows actually support the answer, so a row is cited
 * only when the two agree. Two records can genuinely share a project, a manager or
 * an allocation, and that similarity is not evidence: only the rows the citation
 * itself names are returned. An empty list means the citation carries no locator,
 * which leaves the viewer to derive a row from the evidence rather than guess one.
 */
export const getEvidenceRows = (citation, contract = null) => {
  if (!citation) return [];
  const metadata = citation.metadata || {};
  const located = [
    ...numericRows(citation.row_numbers),
    ...numericRows(citation.row_number),
    ...numericRows(metadata.row_numbers),
    ...numericRows(metadata.row),
  ];
  const filtered = [
    ...numericRows(citation.highlight_rows),
    ...(Array.isArray(citation.highlight_cells) ? citation.highlight_cells.map((cell) => cell?.row) : []),
  ];
  const agreed = located.filter((row) => filtered.includes(row));
  // The contract outranks a located row the answer did not render: a joined
  // lookup can point at the neighbouring row it read a field from while the
  // displayed record is the one the filtered result kept.
  const fromContract = getContractRows(citation, contract);
  const rows = fromContract.length
    ? fromContract
    : agreed.length
      ? agreed
      : located.length
        ? located
        : filtered;
  return [...new Set(rows)].sort((a, b) => a - b);
};

/**
 * The columns of a cited row that the answer quotes, when the citation says so.
 * An empty list leaves the viewer to match the row's own cell values.
 */
export const getEvidenceColumns = (citation, row) => {
  const cells = Array.isArray(citation?.highlight_cells) ? citation.highlight_cells : [];
  if (!cells.length || row == null) return [];
  return cells
    .filter((cell) => cell && Number(cell.row) === Number(row) && cell.column)
    .map((cell) => String(cell.column));
};

/**
 * Build a URL to the raw file for a citation.
 */
export const getDocumentUrl = (citation, mode = 'enterprise', conversationId) => {
  const filename = citation?.filename || citation?.documentName || '';
  if (!filename) return null;
  const documentName = filename.split(/[/\\]/).pop() || filename;
  const base = API_URL || '';
  const isPdf = documentName.toLowerCase().endsWith('.pdf');
  const token = getAccessToken();

  let url;
  if (mode === 'upload') {
    if (!conversationId) return null;
    url = isPdf
      ? `${base}/workspace/conversations/${encodeURIComponent(conversationId)}/files/${encodeURIComponent(documentName)}/pdf`
      : `${base}/workspace/conversations/${encodeURIComponent(conversationId)}/files/${encodeURIComponent(documentName)}/raw`;
  } else {
    url = isPdf
      ? `${base}/knowledge/pdf/${encodeURIComponent(documentName)}`
      : `${base}/knowledge/file/${encodeURIComponent(documentName)}`;
  }

  return token ? `${url}?token=${encodeURIComponent(token)}` : url;
};

/**
 * Build a URL to the source PDF for a citation (backwards compatible).
 */
export const getPdfUrl = (citation, mode = 'enterprise', conversationId) => {
  return getDocumentUrl(citation, mode, conversationId);
};

/**
 * Build a URL to the structured preview endpoint.
 */
export const getPreviewUrl = (citation, mode = 'enterprise', conversationId) => {
  const filename = citation?.filename || citation?.documentName || '';
  if (!filename) return null;
  const documentName = filename.split(/[/\\]/).pop() || filename;
  const base = API_URL || '';
  const token = getAccessToken();

  let url;
  if (mode === 'upload') {
    if (!conversationId) return null;
    url = `${base}/workspace/conversations/${encodeURIComponent(conversationId)}/files/${encodeURIComponent(documentName)}/preview`;
  } else {
    url = `${base}/knowledge/preview/${encodeURIComponent(documentName)}`;
  }

  return token ? `${url}?token=${encodeURIComponent(token)}` : url;
};

/**
 * Normalize a bounding box to a set of rects relative to a page or image.
 */
export const normalizeHighlights = (citation, pageWidth = 1, pageHeight = 1) => {
  const raw = citation?.bbox;

  const toRect = (box) => {
    let x0, y0, x1, y1;
    if (Array.isArray(box)) {
      [x0, y0, x1, y1] = box;
    } else if (box && typeof box === 'object') {
      x0 = box.x0 ?? box.x ?? 0;
      y0 = box.y0 ?? box.y ?? 0;
      x1 = box.x1 ?? box.x0 ?? box.x;
      y1 = box.y1 ?? box.y0 ?? box.y;
    } else {
      return null;
    }
    if (x0 == null || y0 == null || x1 == null || y1 == null) return null;
    const w = Math.max(x1 - x0, 1);
    const h = Math.max(y1 - y0, 1);
    return {
      x: x0 / pageWidth,
      y: y0 / pageHeight,
      w: w / pageWidth,
      h: h / pageHeight,
    };
  };

  if (Array.isArray(raw)) {
    if (raw.length >= 4 && typeof raw[0] === 'number') {
      const rect = toRect(raw);
      return rect ? [rect] : [];
    }
    return raw.map(toRect).filter(Boolean);
  }

  if (raw && typeof raw === 'object') {
    const rect = toRect(raw);
    return rect ? [rect] : [];
  }

  return [];
};

/**
 * Compute a similarity score to display on the citation card.
 */
export const getSimilarityScore = (citation) => {
  const value =
    citation?.similarity_score ??
    citation?.relevance ??
    citation?.semantic_score ??
    citation?.keyword_score;
  if (value == null) return null;
  return Math.max(0, Math.min(1, value));
};

/** Format a score as a percentage string. */
export const formatScore = (score) =>
  score == null ? null : `${Math.round(score * 100)}%`;

/**
 * Pale-pink highlight color constants.
 */
export const PALE_PINK_COLOR = '#F8DDE6';
export const PALE_PINK_BORDER = '#F4A7BB';
export const PALE_PINK_TEXT = '#8B264A';

/**
 * Filter list of citations for PDF sources.
 */
export const getPdfCitations = (citations = []) =>
  (citations || []).filter((cite) => detectSourceType(cite) === 'pdf');

/**
 * Build URL to evidence PDF endpoint.
 */
export const getEvidencePdfUrl = (mode = 'enterprise', conversationId = null) => {
  const base = API_URL || '';
  const token = getAccessToken();
  const url = mode === 'upload' && conversationId
    ? `${base}/workspace/evidence-pdf`
    : `${base}/knowledge/evidence-pdf`;
  return token ? `${url}?token=${encodeURIComponent(token)}` : url;
};
