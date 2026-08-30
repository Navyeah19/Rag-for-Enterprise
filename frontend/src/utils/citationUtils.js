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
