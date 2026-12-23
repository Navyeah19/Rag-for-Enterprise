import { useEffect, useState, useRef, useMemo } from 'react';
import { Document, Page, pdfjs } from 'react-pdf';
import {
  X,
  ZoomIn,
  ZoomOut,
  ChevronLeft,
  ChevronRight,
  Loader2,
  Table2,
  Presentation,
  FileText,
  ImageIcon,
  FileCode,
  Info,
  Maximize2,
  Minimize2,
  Layers,
  AlertTriangle,
  Highlighter,
  Download,
} from 'lucide-react';
import {
  detectSourceType,
  getDocumentUrl,
  getPreviewUrl,
  getLocationLabel,
  getEvidenceRows,
  getEvidenceColumns,
  getAppliedPredicates,
  normalizeHighlights,
  PALE_PINK_COLOR,
  PALE_PINK_BORDER,
} from '../utils/citationUtils';
import { getDocumentPreview, fetchCombinedEvidencePdf } from '../services/api';

if (typeof window !== 'undefined' && typeof pdfjs !== 'undefined' && pdfjs?.GlobalWorkerOptions) {
  try {
    pdfjs.GlobalWorkerOptions.workerSrc = new URL(
      'pdfjs-dist/build/pdf.worker.min.mjs',
      import.meta.url
    ).toString();
  } catch {
    // Ignore worker assignment error in testing/node environment
  }
}

/**
 * Escapes characters for regex usage.
 */
const escapeRegExp = (str) => String(str).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');

/**
 * Generic text highlighter that highlights phrases and keywords matching the retrieved evidence in pale pink.
 */
const HighlightedText = ({ text, evidence }) => {
  if (!text) return null;
  if (!evidence) return <>{text}</>;

  // Extract significant words (3+ chars, ignore common boilerplate)
  const stopWords = new Set(['the', 'and', 'for', 'with', 'from', 'this', 'that', 'are', 'was', 'were', 'our', 'will', 'have', 'has']);
  const tokens = String(evidence)
    .replace(/[^\w\s-]/g, ' ')
    .split(/\s+/)
    .map((t) => t.trim())
    .filter((t) => t.length >= 3 && !stopWords.has(t.toLowerCase()));

  if (tokens.length === 0) return <>{text}</>;

  // Sort by descending length so longer phrases match first
  const uniqueTokens = Array.from(new Set(tokens)).sort((a, b) => b.length - a.length);
  const pattern = new RegExp(`(${uniqueTokens.map(escapeRegExp).join('|')})`, 'gi');
  const parts = String(text).split(pattern);

  return (
    <>
      {parts.map((part, idx) =>
        pattern.test(part) ? (
          <mark
            key={idx}
            className="bg-[#F8DDE6]/40 text-[#FCE7F0] px-1 py-0.5 rounded font-medium border-b border-[#F4A7BB]/60"
          >
            {part}
          </mark>
        ) : (
          part
        )
      )}
    </>
  );
};

const EvidenceViewer = ({
  file: initialFile,
  page: initialPage = 1,
  highlights: initialHighlights = [],
  citation: initialCitation,
  citations = [],
  currentIndex = 0,
  mode = 'enterprise',
  conversationId,
  evidenceContract = null,
  question = '',
  onClose,
}) => {
  const [activeCitationIndex, setActiveCitationIndex] = useState(currentIndex);
  const [isMaximized, setIsMaximized] = useState(false);

  // Active citation resolution
  const activeCitation =
    citations && citations.length > 0 && citations[activeCitationIndex]
      ? citations[activeCitationIndex]
      : initialCitation || { documentName: initialFile ? String(initialFile).split('/').pop() : 'Document' };

  const sourceType = detectSourceType(activeCitation);
  const targetPage = activeCitation?.pageNumber || activeCitation?.page || initialPage || 1;
  const targetSheet = activeCitation?.sheet_name || activeCitation?.sheet;
  const evidenceRows = useMemo(
    () => getEvidenceRows(activeCitation, evidenceContract),
    [activeCitation, evidenceContract]
  );
  const appliedPredicates = useMemo(
    () => getAppliedPredicates(activeCitation, evidenceContract),
    [activeCitation, evidenceContract]
  );
  const targetSlide = activeCitation?.slide_number || activeCitation?.slide || 1;
  const evidenceText = activeCitation?.chunk_text || activeCitation?.evidence || activeCitation?.preview || '';
  const locationLabel = getLocationLabel(activeCitation);
  const docUrl = getDocumentUrl(activeCitation, mode, conversationId) || initialFile;
  const previewUrl = getPreviewUrl(activeCitation, mode, conversationId);

  // PDF Viewer State (supports full-page combined multi-document PDF)
  const [numPages, setNumPages] = useState(0);
  const [currentPage, setCurrentPage] = useState(targetPage);
  const [scale, setScale] = useState(1.0);
  const [pageWidth, setPageWidth] = useState(0);
  const [pageHeight, setPageHeight] = useState(0);
  const [pdfLoading, setPdfLoading] = useState(true);
  const [pdfError, setPdfError] = useState(null);

  // Combined Evidence PDF state
  const [combinedPdfUrl, setCombinedPdfUrl] = useState(null);
  const [combinedMapping, setCombinedMapping] = useState([]);
  const [activeCombinedPage, setActiveCombinedPage] = useState(1);

  // Structured Data Preview State (Spreadsheet, PPTX, Doc)
  const [previewData, setPreviewData] = useState(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState(null);
  const [activeSheet, setActiveSheet] = useState(targetSheet || null);
  const [currentSlideIndex, setCurrentSlideIndex] = useState(targetSlide);

  const tableRowRef = useRef(null);
  const scrollContainerRef = useRef(null);
  const pageRefs = useRef({});

  // Sync state when citation switches
  useEffect(() => {
    setCurrentPage(targetPage);
    setCurrentSlideIndex(targetSlide);
    setActiveSheet(targetSheet || null);
    setPreviewData(null);
    setPreviewError(null);
    setPreviewLoading(false);
  }, [activeCitationIndex, targetPage, targetSlide, targetSheet]);

  // Fetch combined evidence PDF for PDF citations
  useEffect(() => {
    let isCancelled = false;
    const hasPdfSources = sourceType === 'pdf' || (citations || []).some((c) => detectSourceType(c) === 'pdf');

    if (hasPdfSources) {
      setPdfLoading(true);
      setPdfError(null);

      const pdfList = (citations && citations.length > 0) ? citations : (activeCitation ? [activeCitation] : []);

      if (typeof fetchCombinedEvidencePdf === 'function') {
        fetchCombinedEvidencePdf({
          citations: pdfList,
          question: question || evidenceContract?.question || '',
          workspace: mode,
          conversationId,
        })
          .then(({ blobUrl, mapping }) => {
            if (isCancelled) return;
            setCombinedPdfUrl(blobUrl);
            setCombinedMapping(mapping || []);

            // Locate starting combined page for currently active citation
            const currentDoc = (activeCitation?.documentName || activeCitation?.filename || '').toLowerCase();
            const targetEntry = (mapping || []).find(
              (m) => m.source_filename?.toLowerCase() === currentDoc && m.original_page === targetPage
            );

            if (targetEntry) {
              setActiveCombinedPage(targetEntry.combined_page);
            } else if (mapping && mapping.length > 1) {
              setActiveCombinedPage(2); // First evidence page
            } else {
              setActiveCombinedPage(1);
            }
            setPdfLoading(false);
          })
          .catch((err) => {
            if (isCancelled) return;
            // Fallback gracefully to individual file URL
            loggerWarning('combined_pdf_fallback', err);
            setPdfLoading(false);
          });
      } else {
        setPdfLoading(false);
      }
    }

    return () => {
      isCancelled = true;
    };
  }, [citations, mode, conversationId, question, evidenceContract]);

  const loggerWarning = (tag, err) => {
    if (typeof console !== 'undefined' && console.warn) {
      console.warn(tag, err);
    }
  };

  // Scroll to target page when active citation changes
  useEffect(() => {
    if (sourceType === 'pdf' && combinedMapping?.length > 0) {
      const currentDoc = (activeCitation?.documentName || activeCitation?.filename || '').toLowerCase();
      const targetEntry = combinedMapping.find(
        (m) => m.source_filename?.toLowerCase() === currentDoc && m.original_page === targetPage
      );
      const targetCombinedPage = targetEntry ? targetEntry.combined_page : (targetPage > 1 ? targetPage : 2);
      setActiveCombinedPage(targetCombinedPage);

      const targetEl = document.getElementById(`pdf-page-${targetCombinedPage}`);
      if (targetEl && typeof targetEl.scrollIntoView === 'function') {
        targetEl.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }
    }
  }, [activeCitationIndex, combinedMapping, sourceType, targetPage, activeCitation]);

  // Track currently visible page during vertical scrolling
  const handlePdfScroll = (e) => {
    const container = e.currentTarget;
    if (!container || !numPages) return;
    const containerTop = container.scrollTop;

    let closestPage = activeCombinedPage;
    let minDistance = Infinity;

    for (let p = 1; p <= numPages; p++) {
      const el = document.getElementById(`pdf-page-${p}`);
      if (el) {
        const distance = Math.abs(el.offsetTop - containerTop - 30);
        if (distance < minDistance) {
          minDistance = distance;
          closestPage = p;
        }
      }
    }

    if (closestPage !== activeCombinedPage) {
      setActiveCombinedPage(closestPage);
    }
  };

  // Fetch structured preview data using authenticated api client
  useEffect(() => {
    if (['spreadsheet', 'presentation', 'document'].includes(sourceType) && previewUrl) {
      setPreviewLoading(true);
      setPreviewError(null);
      getDocumentPreview(previewUrl)
        .then((data) => {
          setPreviewData(data);
          if (targetSheet) {
            setActiveSheet(targetSheet);
          } else if (data?.sheet_names && data.sheet_names.length > 0) {
            setActiveSheet(data.default_sheet || data.sheet_names[0]);
          }
          setPreviewLoading(false);
        })
        .catch((err) => {
          setPreviewError(err?.message || 'Preview unavailable');
          setPreviewLoading(false);
        });
    }
  }, [previewUrl, sourceType, targetSheet]);

  // Generic cell match tester
  const isCellMatchingEvidence = (cellVal) => {
    if (!cellVal || !evidenceText) return false;
    const strVal = String(cellVal).trim().toLowerCase();
    if (strVal.length < 2) return false;
    return String(evidenceText).toLowerCase().includes(strVal);
  };

  const renderedSheet = activeSheet || previewData?.default_sheet || previewData?.sheet_names?.[0] || null;
  const citedSheetIsRendered =
    !targetSheet ||
    !renderedSheet ||
    String(renderedSheet).toLowerCase() === String(targetSheet).toLowerCase();

  const locatedOrMatchedRows = useMemo(() => {
    if (evidenceRows.length) return evidenceRows;
    const sheetObj =
      previewData?.sheets?.[renderedSheet] || Object.values(previewData?.sheets || {})[0];
    if (!sheetObj?.rows?.length || !evidenceText) return [];
    let best = null;
    let bestMatches = 0;
    let tied = false;
    for (const row of sheetObj.rows) {
      const matches = (row.cells || []).filter((cell) => isCellMatchingEvidence(cell)).length;
      if (matches > bestMatches) {
        best = row.row;
        bestMatches = matches;
        tied = false;
      } else if (matches === bestMatches && matches > 0) {
        tied = true;
      }
    }
    return bestMatches > 0 && !tied ? [Number(best)] : [];
  }, [evidenceRows, previewData, renderedSheet, evidenceText]);

  const highlightedRows = citedSheetIsRendered ? locatedOrMatchedRows : [];
  const evidenceRowSet = new Set(highlightedRows);
  const primaryEvidenceRow = highlightedRows.length ? highlightedRows[0] : null;

  // Auto-scroll to highlighted row in spreadsheets
  useEffect(() => {
    if (tableRowRef.current && typeof tableRowRef.current.scrollIntoView === 'function') {
      tableRowRef.current.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
  }, [previewData, activeSheet, primaryEvidenceRow]);

  // Keyboard navigation
  useEffect(() => {
    const onKey = (e) => {
      if (e.key === 'Escape') onClose?.();
      if (e.key === 'ArrowRight' && citations.length > 1) {
        setActiveCitationIndex((idx) => Math.min(idx + 1, citations.length - 1));
      }
      if (e.key === 'ArrowLeft' && citations.length > 1) {
        setActiveCitationIndex((idx) => Math.max(idx - 1, 0));
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose, citations.length]);

  const zoomIn = () => setScale((s) => Math.min(s + 0.25, 3.0));
  const zoomOut = () => setScale((s) => Math.max(s - 0.25, 0.5));

  const activeBBoxes = normalizeHighlights(activeCitation, pageWidth, pageHeight);
  const highlights = activeBBoxes.length > 0
    ? activeBBoxes
    : (activeCitationIndex === currentIndex ? initialHighlights : []);

  // Session cookies authenticate the PDF request; no token is placed in the URL.
  const pdfFileSource = combinedPdfUrl ? combinedPdfUrl : docUrl;

  const currentMeta = (combinedMapping || []).find((m) => m.combined_page === activeCombinedPage);
  const currentSourceDocName = currentMeta?.source_filename || activeCitation?.documentName || activeCitation?.filename || 'Document Preview';

  return (
    <div className={`fixed z-[100] flex flex-col bg-background/95 backdrop-blur-md border border-white/10 shadow-2xl transition-all duration-200 ${
      isMaximized ? 'inset-0' : 'inset-4 md:inset-8 lg:inset-12 rounded-2xl overflow-hidden'
    }`}>
      {/* Top Header Bar */}
      <div className="flex items-center justify-between px-5 py-3.5 border-b border-white/10 bg-white/[0.02]">
        <div className="flex items-center gap-3 min-w-0">
          <div className="w-8 h-8 rounded-lg bg-primary/20 flex items-center justify-center flex-shrink-0 text-primary">
            {sourceType === 'spreadsheet' && <Table2 className="w-4 h-4 text-emerald-400" />}
            {sourceType === 'presentation' && <Presentation className="w-4 h-4 text-amber-400" />}
            {sourceType === 'image' && <ImageIcon className="w-4 h-4 text-primary" />}
            {sourceType === 'document' && <FileCode className="w-4 h-4 text-primary" />}
            {sourceType === 'pdf' && <FileText className="w-4 h-4 text-primary" />}
            {sourceType === 'other' && <FileText className="w-4 h-4 text-muted" />}
          </div>
          <div className="min-w-0">
            <h3 className="text-[1.0625rem] font-semibold text-white truncate max-w-lg" title={currentSourceDocName}>
              {currentSourceDocName}
            </h3>
            <div className="flex flex-wrap items-center gap-2 mt-0.5">
              {sourceType === 'pdf' && numPages > 1 ? (
                <span className="text-[0.8125rem] font-mono text-primary-light">
                  {activeCombinedPage === 1
                    ? `Combined page 1 of ${numPages} | Evidence Index`
                    : `Combined page ${activeCombinedPage} of ${numPages} | Source: ${currentMeta?.source_filename || activeCitation?.documentName} | Original PDF page ${currentMeta?.original_page || targetPage}`}
                </span>
              ) : (
                <span className="text-[0.8125rem] font-medium text-primary-light">
                  {locationLabel}
                </span>
              )}
              <span className="text-[0.8125rem] uppercase tracking-wider px-2 py-0.5 rounded bg-white/10 text-muted font-mono">
                {sourceType}
              </span>
            </div>
          </div>
        </div>

        {/* Multi-Citation Navigation Controls */}
        {citations && citations.length > 1 && (
          <div className="flex items-center gap-2 px-3 py-1.5 rounded-xl bg-white/[0.05] border border-white/10">
            <span className="text-sm text-muted font-medium">
              Citation <strong className="text-white">{activeCitationIndex + 1}</strong> of {citations.length}
            </span>
            <div className="flex items-center gap-1">
              <button
                onClick={() => setActiveCitationIndex((i) => Math.max(i - 1, 0))}
                disabled={activeCitationIndex <= 0}
                className="p-1 rounded-lg text-muted hover:text-white hover:bg-white/10 disabled:opacity-30 transition-colors"
                title="Previous citation"
              >
                <ChevronLeft className="w-4 h-4" />
              </button>
              <button
                onClick={() => setActiveCitationIndex((i) => Math.min(i + 1, citations.length - 1))}
                disabled={activeCitationIndex >= citations.length - 1}
                className="p-1 rounded-lg text-muted hover:text-white hover:bg-white/10 disabled:opacity-30 transition-colors"
                title="Next citation"
              >
                <ChevronRight className="w-4 h-4" />
              </button>
            </div>
          </div>
        )}

        {/* Window Actions */}
        <div className="flex items-center gap-2">
          {sourceType === 'pdf' && (
            <div className="flex items-center gap-1 mr-2 px-2 py-1 rounded-lg bg-white/[0.04] border border-white/5 text-sm text-muted">
              <button onClick={zoomOut} className="p-1 hover:text-white" title="Zoom out">
                <ZoomOut className="w-4 h-4" />
              </button>
              <button onClick={() => setScale(1.0)} className="w-14 text-center font-mono hover:text-white cursor-pointer px-1 py-0.5 rounded hover:bg-white/10" title="Fit to Width">
                {Math.round(scale * 100)}%
              </button>
              <button onClick={zoomIn} className="p-1 hover:text-white" title="Zoom in">
                <ZoomIn className="w-4 h-4" />
              </button>
            </div>
          )}
          {combinedPdfUrl && (
            <a
              href={combinedPdfUrl}
              download="Evidence_Combined.pdf"
              className="p-2 rounded-lg text-muted hover:text-white hover:bg-white/10 transition-colors"
              title="Download Evidence PDF"
            >
              <Download className="w-4 h-4" />
            </a>
          )}
          <button
            onClick={() => setIsMaximized(!isMaximized)}
            className="p-2 rounded-lg text-muted hover:text-white hover:bg-white/10 transition-colors"
            title={isMaximized ? 'Restore' : 'Maximize'}
          >
            {isMaximized ? <Minimize2 className="w-4 h-4" /> : <Maximize2 className="w-4 h-4" />}
          </button>
          <button
            onClick={onClose}
            className="p-2 rounded-lg text-muted hover:text-white hover:bg-red-500/20 hover:text-red-400 transition-colors"
            title="Close (Esc)"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      </div>

      {/* Citations Tab Bar (for multi-citation cross-document jumping) */}
      {citations && citations.length > 1 && (
        <div className="flex items-center gap-2 px-5 py-2.5 border-b border-white/5 bg-white/[0.01] overflow-x-auto">
          <Layers className="w-4 h-4 text-muted flex-shrink-0" />
          <span className="text-[0.8125rem] text-muted flex-shrink-0">Cited Sources:</span>
          {citations.map((cite, idx) => {
            const isSelected = idx === activeCitationIndex;
            const label = cite?.documentName || cite?.filename || `Source ${idx + 1}`;
            const loc = getLocationLabel(cite);
            return (
              <button
                key={idx}
                onClick={() => setActiveCitationIndex(idx)}
                className={`flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-sm transition-all flex-shrink-0 ${
                  isSelected
                    ? 'bg-primary text-white font-medium shadow-md shadow-primary/20'
                    : 'bg-white/[0.04] text-muted hover:text-white hover:bg-white/[0.08]'
                }`}
              >
                <span className="truncate max-w-[160px]">{label}</span>
                <span className="text-[0.8125rem] opacity-75 font-mono">({loc})</span>
              </button>
            );
          })}
        </div>
      )}

      {/* Main Content Area */}
      <div className="flex-1 flex flex-col md:flex-row overflow-hidden bg-black/40">
        {/* Document Viewer Container with Vertical Scrolling */}
        <div
          ref={scrollContainerRef}
          data-testid="pdf-multi-page-scroll"
          onScroll={handlePdfScroll}
          className="flex-1 overflow-auto p-4 md:p-6 flex flex-col items-center justify-start scroll-smooth"
        >
          {/* PDF Viewer: Full-Page Multi-Document Scrollable Evidence Viewer */}
          {sourceType === 'pdf' && (
            <div className="relative w-full max-w-4xl flex flex-col items-center">
              {pdfLoading && !pdfError && (
                <div className="flex items-center gap-2 py-12 text-muted">
                  <Loader2 className="w-5 h-5 animate-spin text-primary" />
                  <span className="text-sm">Loading full-page PDF evidence...</span>
                </div>
              )}

              {pdfError ? (
                <div className="p-8 text-center flex flex-col items-center justify-center max-w-2xl mx-auto gap-4">
                  <div className="flex items-center gap-2 text-amber-400 bg-amber-500/10 px-4 py-2.5 rounded-xl border border-amber-500/20 text-sm">
                    <AlertTriangle className="w-4 h-4 flex-shrink-0" />
                    <span>PDF rendering unavailable — showing retrieved evidence passage below</span>
                  </div>
                  {evidenceText && (
                    <div className="w-full text-left p-5 rounded-xl bg-white/[0.04] border border-white/10 text-[0.9375rem] text-white/90 leading-relaxed font-sans shadow-inner">
                      {evidenceText}
                    </div>
                  )}
                </div>
              ) : (
                <Document
                  file={pdfFileSource}
                  options={{ withCredentials: true }}
                  onLoadSuccess={({ numPages }) => {
                    setNumPages(numPages);
                    setPdfLoading(false);
                    setPdfError(null);
                  }}
                  onLoadError={(err) => {
                    setPdfLoading(false);
                    setPdfError(err?.message || 'Could not load PDF');
                  }}
                  loading={null}
                >
                  <div className="flex flex-col gap-6 items-center w-full py-2">
                    {Array.from(new Array(numPages || 1), (el, index) => {
                      const pageNum = index + 1;
                      const isIndexPage = pageNum === 1;
                      const pageMeta = (combinedMapping || []).find((m) => m.combined_page === pageNum);

                      return (
                        <div
                          key={`page_${pageNum}`}
                          id={`pdf-page-${pageNum}`}
                          data-combined-page={pageNum}
                          ref={(el) => {
                            pageRefs.current[pageNum] = el;
                          }}
                          className="relative shadow-2xl rounded-lg overflow-hidden border border-white/10 bg-white flex flex-col items-center w-full"
                        >
                          {/* Non-obstructive page banner */}
                          <div className="w-full bg-black/90 border-b border-white/10 px-4 py-2.5 flex items-center justify-between text-[0.8125rem] text-secondary-text select-none">
                            <div className="flex items-center gap-2 truncate">
                              <span className="font-semibold text-white">
                                Combined page {pageNum} of {numPages}
                              </span>
                              <span className="text-muted">|</span>
                              {isIndexPage ? (
                                <span className="text-primary-light font-medium">Evidence Verification Index</span>
                              ) : pageMeta ? (
                                <span className="truncate">
                                  Source: <strong className="text-white">{pageMeta.source_filename}</strong> | Original PDF page <strong className="text-white">{pageMeta.original_page}</strong>
                                </span>
                              ) : (
                                <span className="truncate">
                                  Source: <strong className="text-white">{activeCitation?.documentName || 'Document'}</strong> | Original PDF page <strong className="text-white">{targetPage}</strong>
                                </span>
                              )}
                            </div>
                            {pageMeta?.evidence_summary && (
                              <span className="text-[0.8125rem] text-pink-300/80 truncate max-w-xs font-mono hidden sm:inline" title={pageMeta.evidence_summary}>
                                {pageMeta.evidence_summary}
                              </span>
                            )}
                          </div>

                          <Page
                            pageNumber={pageNum}
                            renderTextLayer={false}
                            renderAnnotationLayer={false}
                            onLoadSuccess={({ width, height }) => {
                              setPageWidth(width);
                              setPageHeight(height);
                            }}
                            scale={scale}
                            loading={
                              <div className="flex items-center justify-center h-96 w-full text-muted">
                                <Loader2 className="w-5 h-5 animate-spin text-primary" />
                              </div>
                            }
                          />

                          {/* Fallback client overlay if bounding box highlights are supplied */}
                          {pageWidth > 0 && pageHeight > 0 && pageNum === targetPage && highlights.length > 0 && (
                            <div
                              className="absolute inset-0 pointer-events-none"
                              style={{
                                top: '34px',
                                width: pageWidth * scale,
                                height: pageHeight * scale,
                              }}
                            >
                              {highlights.map((rect, i) => (
                                <div
                                  key={i}
                                  className="absolute bg-[#F8DDE6]/55 border border-[#F4A7BB]/80 rounded-sm shadow-sm"
                                  style={{
                                    left: `${rect.x * 100}%`,
                                    top: `${rect.y * 100}%`,
                                    width: `${rect.w * 100}%`,
                                    height: `${rect.h * 100}%`,
                                  }}
                                />
                              ))}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </Document>
              )}

              {/* PDF Info Bar */}
              {!pdfError && highlights.length === 0 && (
                <div className="mt-3 flex items-center gap-2 text-sm text-muted bg-white/[0.04] px-4 py-2 rounded-xl border border-white/5">
                  <Info className="w-4 h-4 text-primary" />
                  <span>Viewing Page {activeCombinedPage}. Pale-pink highlights mark verified evidence.</span>
                </div>
              )}
            </div>
          )}

          {/* Spreadsheet Viewer (Excel / CSV) */}
          {sourceType === 'spreadsheet' && (
            <div className="w-full h-full flex flex-col bg-background/50 rounded-xl border border-white/10 overflow-hidden">
              {previewLoading && (
                <div className="flex items-center justify-center h-64 text-muted gap-2.5">
                  <Loader2 className="w-5 h-5 animate-spin text-emerald-400" />
                  <span className="text-[0.9375rem]">Loading spreadsheet rows...</span>
                </div>
              )}

              {previewError && (
                <div className="p-8 text-center flex flex-col items-center justify-center max-w-2xl mx-auto gap-4 my-auto">
                  <div className="flex items-center gap-2 text-amber-400 bg-amber-500/10 px-4 py-2.5 rounded-xl border border-amber-500/20 text-sm">
                    <Info className="w-4 h-4 flex-shrink-0" />
                    <span>Preview unavailable ({previewError}) — showing retrieved evidence passage below</span>
                  </div>
                  {evidenceText && (
                    <div className="w-full text-left p-5 rounded-xl bg-white/[0.04] border border-white/10 text-[0.9375rem] text-white/90 leading-relaxed font-mono whitespace-pre-wrap">
                      {evidenceText}
                    </div>
                  )}
                </div>
              )}

              {previewData && !previewError && (
                <>
                  {/* Sheet Tabs */}
                  {previewData.sheet_names && previewData.sheet_names.length > 1 && (
                    <div className="flex items-center gap-1.5 px-3 py-2.5 border-b border-white/10 bg-white/[0.02] overflow-x-auto">
                      {previewData.sheet_names.map((name) => (
                        <button
                          key={name}
                          onClick={() => setActiveSheet(name)}
                          className={`px-3.5 py-1.5 rounded-md text-sm font-medium transition-colors ${
                            (activeSheet || previewData.default_sheet) === name
                              ? 'bg-emerald-500/20 text-emerald-300 border border-emerald-500/30'
                              : 'text-muted hover:text-white'
                          }`}
                        >
                          {name}
                        </button>
                      ))}
                    </div>
                  )}

                  {/* Spreadsheet Grid with Row & Cell Highlighting */}
                  {(() => {
                    const currentSheetObj = previewData.sheets?.[activeSheet || previewData.default_sheet] || Object.values(previewData.sheets || {})[0];
                    const headers = currentSheetObj?.headers || [];
                    const rows = currentSheetObj?.rows || [];

                    return (
                      <div tabIndex={0} role="region" aria-label="Spreadsheet evidence preview" className="flex-1 overflow-auto">
                        <table className="w-full text-left text-sm border-collapse font-mono">
                          <thead className="bg-white/[0.06] sticky top-0 z-10 border-b border-white/10">
                            <tr>
                              <th className="px-3.5 py-2.5 text-muted font-semibold w-14 text-center border-r border-white/5">#</th>
                              {headers.map((h, i) => (
                                <th key={i} className="px-3.5 py-2.5 text-white/90 font-semibold border-r border-white/5 whitespace-nowrap">
                                  {h}
                                </th>
                              ))}
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-white/5">
                            {rows.map((r, rIdx) => {
                              const isEvidenceRow = evidenceRowSet.has(Number(r.row));
                              const citedColumns = isEvidenceRow ? getEvidenceColumns(activeCitation, r.row) : [];
                              return (
                                <tr
                                  key={rIdx}
                                  ref={Number(r.row) === primaryEvidenceRow ? tableRowRef : null}
                                  data-evidence-row={isEvidenceRow ? 'true' : undefined}
                                  className={`transition-colors ${
                                    isEvidenceRow
                                      ? 'bg-emerald-500/25 border-y-2 border-emerald-400 font-semibold text-white'
                                      : 'hover:bg-white/[0.02] text-white/80'
                                  }`}
                                >
                                  <td className={`px-3.5 py-2.5 text-center border-r border-white/5 ${
                                    isEvidenceRow ? 'text-emerald-300 font-bold bg-emerald-500/35 flex items-center justify-center gap-1' : 'text-muted'
                                  }`}>
                                    {isEvidenceRow && <Highlighter className="w-3.5 h-3.5 text-emerald-300" />}
                                    <span>{r.row}</span>
                                  </td>
                                  {(r.cells || []).map((cellVal, cIdx) => {
                                    const isEvidenceCell = isEvidenceRow && (
                                      citedColumns.length
                                        ? citedColumns.includes(String(headers[cIdx] ?? ''))
                                        : isCellMatchingEvidence(cellVal)
                                    );
                                    return (
                                      <td
                                        key={cIdx}
                                        data-evidence-cell={isEvidenceCell ? 'true' : undefined}
                                        className={`px-3.5 py-2.5 border-r border-white/5 whitespace-nowrap ${
                                          isEvidenceCell
                                            ? 'bg-[#F8DDE6]/35 text-pink-200 font-semibold border-b border-[#F4A7BB]/50'
                                            : ''
                                        }`}
                                      >
                                        {cellVal}
                                      </td>
                                    );
                                  })}
                                </tr>
                              );
                            })}
                          </tbody>
                        </table>
                      </div>
                    );
                  })()}
                </>
              )}
            </div>
          )}

          {/* Presentation Viewer (PPTX) */}
          {sourceType === 'presentation' && (
            <div className="w-full max-w-4xl flex flex-col gap-5">
              {previewLoading && (
                <div className="flex items-center justify-center py-12 text-muted gap-2.5">
                  <Loader2 className="w-5 h-5 animate-spin text-amber-400" />
                  <span className="text-[0.9375rem]">Loading presentation slides...</span>
                </div>
              )}

              {previewError && (
                <div className="p-8 text-center flex flex-col items-center justify-center max-w-2xl mx-auto gap-4">
                  <div className="flex items-center gap-2 text-amber-400 bg-amber-500/10 px-4 py-2.5 rounded-xl border border-amber-500/20 text-sm">
                    <Info className="w-4 h-4 flex-shrink-0" />
                    <span>Presentation preview unavailable — showing retrieved evidence passage below</span>
                  </div>
                  {evidenceText && (
                    <div className="w-full text-left p-5 rounded-xl bg-white/[0.04] border border-white/10 text-[0.9375rem] text-white/90 leading-relaxed font-sans shadow-inner">
                      {evidenceText}
                    </div>
                  )}
                </div>
              )}

              {previewData?.slides && !previewError && (
                <div className="flex flex-col gap-5">
                  {previewData.slides
                    .filter((s) => !targetSlide || s.slide === currentSlideIndex)
                    .map((slide, idx) => (
                      <div
                        key={idx}
                        className="p-7 rounded-2xl bg-white/[0.03] border border-amber-500/30 shadow-xl"
                      >
                        <div className="flex items-center justify-between pb-3.5 border-b border-white/10 mb-4">
                          <span className="px-3 py-1 rounded-lg bg-amber-500/20 text-amber-300 font-medium text-sm">
                            Slide {slide.slide}
                          </span>
                          <h4 className="text-[1.125rem] font-semibold text-white">
                            <HighlightedText text={slide.title} evidence={evidenceText} />
                          </h4>
                        </div>
                        <div className="text-[0.9375rem] sm:text-base text-white/90 leading-relaxed whitespace-pre-wrap font-sans">
                          <HighlightedText text={slide.text} evidence={evidenceText} />
                        </div>
                      </div>
                    ))}

                  {/* Slide Navigation */}
                  {previewData.total_slides > 1 && (
                    <div className="flex items-center justify-center gap-3 py-2">
                      <button
                        onClick={() => setCurrentSlideIndex((s) => Math.max(s - 1, 1))}
                        disabled={currentSlideIndex <= 1}
                        className="px-4 py-2 rounded-lg bg-white/10 text-white text-sm font-medium disabled:opacity-30"
                      >
                        Previous Slide
                      </button>
                      <span className="text-sm text-muted">
                        Slide {currentSlideIndex} of {previewData.total_slides}
                      </span>
                      <button
                        onClick={() => setCurrentSlideIndex((s) => Math.min(s + 1, previewData.total_slides))}
                        disabled={currentSlideIndex >= previewData.total_slides}
                        className="px-4 py-2 rounded-lg bg-white/10 text-white text-sm font-medium disabled:opacity-30"
                      >
                        Next Slide
                      </button>
                    </div>
                  )}
                </div>
              )}
            </div>
          )}

          {/* Image Viewer */}
          {sourceType === 'image' && (
            <div className="relative max-w-4xl flex flex-col items-center">
              <div className="relative rounded-xl overflow-hidden border border-primary/30 shadow-2xl bg-black/60">
                <img
                  src={docUrl}
                  alt={activeCitation?.documentName || 'Visual Evidence'}
                  className="max-h-[70vh] object-contain"
                />
                {highlights.length > 0 && highlights.map((rect, i) => (
                  <div
                    key={i}
                    className="absolute bg-[#F8DDE6]/55 border border-[#F4A7BB]/80 rounded-sm shadow-lg pointer-events-none"
                    style={{
                      left: `${rect.x * 100}%`,
                      top: `${rect.y * 100}%`,
                      width: `${rect.w * 100}%`,
                      height: `${rect.h * 100}%`,
                    }}
                  />
                ))}
              </div>
              {highlights.length === 0 && (
                <div className="mt-3 flex items-center gap-2 text-sm text-glow/80 bg-primary/10 px-3.5 py-1.5 rounded-lg border border-primary/20">
                  <Info className="w-4 h-4" />
                  <span>Full image visual evidence (coordinate bounding-box unavailable)</span>
                </div>
              )}
            </div>
          )}

          {/* Document Viewer (DOCX / TXT / Markdown) */}
          {(sourceType === 'document' || sourceType === 'other') && (
            <div className="w-full max-w-4xl flex flex-col gap-5">
              {previewData?.sections ? (
                previewData.sections.map((sec, idx) => (
                  <div key={idx} className="p-6 rounded-xl bg-white/[0.03] border border-white/10">
                    <h4 className="text-[1.0625rem] font-semibold text-primary mb-2.5">
                      <HighlightedText text={sec.title} evidence={evidenceText} />
                    </h4>
                    <p className="text-[0.9375rem] text-white/85 leading-relaxed whitespace-pre-wrap">
                      <HighlightedText text={sec.text} evidence={evidenceText} />
                    </p>
                  </div>
                ))
              ) : (
                <div className="p-6 rounded-xl bg-white/[0.03] border border-white/10">
                  <p className="text-[0.9375rem] text-white/85 leading-relaxed whitespace-pre-wrap">
                    <HighlightedText text={evidenceText || 'Document content loaded.'} evidence={evidenceText} />
                  </p>
                </div>
              )}
            </div>
          )}
        </div>

        {/* Evidence & Grounding Sidebar */}
        <div className="w-full md:w-80 lg:w-[400px] border-t md:border-t-0 md:border-l border-white/10 bg-white/[0.015] p-5 flex flex-col gap-4 overflow-y-auto">
          <div className="flex items-center gap-2 text-sm font-semibold text-white uppercase tracking-wider">
            <Info className="w-4 h-4 text-primary" />
            <span>Retrieved Evidence</span>
          </div>

          {evidenceText ? (
            <div className="p-4 rounded-xl bg-[#F8DDE6]/10 border border-[#F4A7BB]/40 text-sm text-white/90 leading-relaxed font-sans shadow-inner">
              <div className="flex flex-wrap items-center justify-between gap-2 mb-2">
                <span className="text-[0.8125rem] text-[#F4A7BB] font-mono font-semibold">GROUNDED PASSAGE</span>
                <span className="text-[0.8125rem] px-2 py-0.5 rounded bg-[#F8DDE6]/20 text-[#FCE7F0] font-mono border border-[#F4A7BB]/30">
                  Pale-Pink Highlight
                </span>
              </div>
              <div className="leading-relaxed">
                {evidenceText}
              </div>
            </div>
          ) : (
            <div className="p-4 rounded-xl bg-white/[0.02] border border-white/5 text-sm text-muted italic">
              Exact passage snippet unavailable. Displaying closest source location above.
            </div>
          )}

          {/* Location Details Card */}
          <div className="p-4 rounded-xl bg-white/[0.02] border border-white/5 flex flex-col gap-2 text-sm">
            <span className="text-[0.8125rem] uppercase tracking-wider text-muted font-mono">Location Details</span>
            <div className="flex justify-between gap-2 text-white/80">
              <span className="text-muted">Document:</span>
              <span className="font-medium truncate max-w-[200px]" title={currentSourceDocName}>
                {currentSourceDocName}
              </span>
            </div>
            {(activeCitation?.pageNumber || activeCitation?.page) && (
              <div className="flex justify-between text-white/80">
                <span className="text-muted">Page:</span>
                <span className="font-mono">{activeCitation.pageNumber || activeCitation.page}</span>
              </div>
            )}
            {(activeCitation?.sheet_name || activeCitation?.sheet) && (
              <div className="flex justify-between text-white/80">
                <span className="text-muted">Sheet:</span>
                <span className="font-medium">{activeCitation.sheet_name || activeCitation.sheet}</span>
              </div>
            )}
            {highlightedRows.length > 0 && (
              <div className="flex justify-between text-white/80">
                <span className="text-muted">Row{highlightedRows.length > 1 ? 's' : ''}:</span>
                <span className="font-mono text-emerald-400 font-bold">{highlightedRows.join(', ')}</span>
              </div>
            )}
            {appliedPredicates.length > 0 && (
              <div className="text-white/80">
                <span className="text-muted">Filters executed over this source:</span>
                <ul className="mt-1 space-y-0.5">
                  {appliedPredicates.map((predicate, i) => (
                    <li key={i} className="font-mono text-[0.8125rem] text-primary truncate" title={`${predicate.column} ${predicate.operator} ${predicate.value}`}>
                      {predicate.column} {predicate.operator} {String(predicate.value)}
                    </li>
                  ))}
                </ul>
              </div>
            )}
            {(activeCitation?.slide_number || activeCitation?.slide) && (
              <div className="flex justify-between text-white/80">
                <span className="text-muted">Slide:</span>
                <span className="font-mono text-amber-400 font-bold">{activeCitation.slide_number || activeCitation.slide}</span>
              </div>
            )}
          </div>

          {/* Evidence Index Summary (if combined PDF has multiple sources) */}
          {combinedMapping && combinedMapping.length > 1 && (
            <div className="p-4 rounded-xl bg-white/[0.02] border border-white/5 flex flex-col gap-2.5 text-sm">
              <span className="text-[0.8125rem] uppercase tracking-wider text-pink-300/80 font-mono font-semibold">
                Combined Evidence Mapping ({combinedMapping.length - 1} pages)
              </span>
              <div className="space-y-1.5 max-h-52 overflow-y-auto pr-1">
                {combinedMapping.map((entry, idx) => {
                  if (entry.combined_page === 1) return null;
                  const isActive = activeCombinedPage === entry.combined_page;
                  return (
                    <button
                      key={idx}
                      onClick={() => {
                        setActiveCombinedPage(entry.combined_page);
                        const el = document.getElementById(`pdf-page-${entry.combined_page}`);
                        if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
                      }}
                      className={`w-full text-left p-2.5 rounded-lg text-sm transition-all flex items-start justify-between gap-2 ${
                        isActive
                          ? 'bg-pink-500/20 text-white border border-pink-500/40'
                          : 'bg-white/[0.03] text-muted hover:text-white hover:bg-white/[0.06]'
                      }`}
                    >
                      <div className="min-w-0 flex-1">
                        <div className="font-medium truncate text-white/90">{entry.source_filename}</div>
                        <div className="text-[0.8125rem] text-muted">Orig Page {entry.original_page}</div>
                      </div>
                      <span className="font-mono text-[0.8125rem] px-2 py-0.5 rounded bg-white/10 text-pink-200">
                        p.{entry.combined_page}
                      </span>
                    </button>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};

export default EvidenceViewer;
