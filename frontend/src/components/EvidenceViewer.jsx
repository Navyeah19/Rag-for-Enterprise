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
} from 'lucide-react';
import {
  detectSourceType,
  getDocumentUrl,
  getPreviewUrl,
  getLocationLabel,
  normalizeHighlights,
} from '../utils/citationUtils';
import { getDocumentPreview, getAccessToken } from '../services/api';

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
 * Generic text highlighter that highlights phrases and keywords matching the retrieved evidence.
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
            className="bg-yellow-400/35 text-yellow-200 px-1 py-0.5 rounded font-medium border-b border-yellow-400/60"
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
  const explicitRow = activeCitation?.row_number || activeCitation?.row;
  const targetSlide = activeCitation?.slide_number || activeCitation?.slide || 1;
  const evidenceText = activeCitation?.chunk_text || activeCitation?.evidence || activeCitation?.preview || '';
  const locationLabel = getLocationLabel(activeCitation);
  const docUrl = getDocumentUrl(activeCitation, mode, conversationId) || initialFile;
  const previewUrl = getPreviewUrl(activeCitation, mode, conversationId);

  // PDF Viewer State
  const [numPages, setNumPages] = useState(0);
  const [currentPage, setCurrentPage] = useState(targetPage);
  const [scale, setScale] = useState(1.0);
  const [pageWidth, setPageWidth] = useState(0);
  const [pageHeight, setPageHeight] = useState(0);
  const [pdfLoading, setPdfLoading] = useState(true);
  const [pdfError, setPdfError] = useState(null);

  // Structured Data Preview State (Spreadsheet, PPTX, Doc)
  const [previewData, setPreviewData] = useState(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [previewError, setPreviewError] = useState(null);
  const [activeSheet, setActiveSheet] = useState(targetSheet || null);
  const [currentSlideIndex, setCurrentSlideIndex] = useState(targetSlide);

  const tableRowRef = useRef(null);

  // Sync state when citation switches
  useEffect(() => {
    setCurrentPage(targetPage);
    setCurrentSlideIndex(targetSlide);
    if (targetSheet) setActiveSheet(targetSheet);
  }, [activeCitationIndex, targetPage, targetSlide, targetSheet]);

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

  // Resolve target row (from citation metadata or dynamic cell matching)
  const effectiveTargetRow = useMemo(() => {
    if (explicitRow) return explicitRow;
    if (!previewData || !evidenceText) return null;
    const sheetObj = previewData.sheets?.[activeSheet || previewData.default_sheet] || Object.values(previewData.sheets || {})[0];
    if (!sheetObj?.rows) return null;
    let bestRow = null;
    let maxMatches = 0;
    for (const r of sheetObj.rows) {
      const matches = (r.cells || []).filter((c) => isCellMatchingEvidence(c)).length;
      if (matches > maxMatches) {
        maxMatches = matches;
        bestRow = r.row;
      }
    }
    return maxMatches > 0 ? bestRow : null;
  }, [explicitRow, previewData, activeSheet, evidenceText]);

  // Auto-scroll to highlighted row in spreadsheets
  useEffect(() => {
    if (tableRowRef.current && typeof tableRowRef.current.scrollIntoView === 'function') {
      tableRowRef.current.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
  }, [previewData, activeSheet, effectiveTargetRow]);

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

  const highlights = normalizeHighlights(activeCitation, pageWidth, pageHeight).length > 0
    ? normalizeHighlights(activeCitation, pageWidth, pageHeight)
    : initialHighlights;

  // Prepare authenticated PDF file descriptor
  const token = getAccessToken();
  const pdfFileSource = typeof docUrl === 'string' && token
    ? { url: docUrl, httpHeaders: { Authorization: `Bearer ${token}` } }
    : docUrl;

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
            {sourceType === 'image' && <ImageIcon className="w-4 h-4 text-purple-400" />}
            {sourceType === 'document' && <FileCode className="w-4 h-4 text-sky-400" />}
            {sourceType === 'pdf' && <FileText className="w-4 h-4 text-primary" />}
            {sourceType === 'other' && <FileText className="w-4 h-4 text-muted" />}
          </div>
          <div className="min-w-0">
            <h3 className="text-sm font-semibold text-white truncate max-w-md" title={activeCitation?.documentName || activeCitation?.filename}>
              {activeCitation?.documentName || activeCitation?.filename || 'Document Preview'}
            </h3>
            <div className="flex items-center gap-2 mt-0.5">
              <span className="text-[11px] font-medium text-primary-light">
                {locationLabel}
              </span>
              <span className="text-[10px] uppercase tracking-wider px-1.5 py-0.2 rounded bg-white/10 text-muted font-mono">
                {sourceType}
              </span>
            </div>
          </div>
        </div>

        {/* Multi-Citation Navigation Controls */}
        {citations && citations.length > 1 && (
          <div className="flex items-center gap-2 px-3 py-1.5 rounded-xl bg-white/[0.05] border border-white/10">
            <span className="text-xs text-muted font-medium">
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
            <div className="flex items-center gap-1 mr-2 px-2 py-1 rounded-lg bg-white/[0.04] border border-white/5 text-xs text-muted">
              <button onClick={zoomOut} className="p-1 hover:text-white" title="Zoom out">
                <ZoomOut className="w-3.5 h-3.5" />
              </button>
              <span className="w-9 text-center font-mono">{Math.round(scale * 100)}%</span>
              <button onClick={zoomIn} className="p-1 hover:text-white" title="Zoom in">
                <ZoomIn className="w-3.5 h-3.5" />
              </button>
            </div>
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
        <div className="flex items-center gap-2 px-5 py-2 border-b border-white/5 bg-white/[0.01] overflow-x-auto">
          <Layers className="w-3.5 h-3.5 text-muted flex-shrink-0" />
          <span className="text-[11px] text-muted flex-shrink-0">Cited Sources:</span>
          {citations.map((cite, idx) => {
            const isSelected = idx === activeCitationIndex;
            const label = cite?.documentName || cite?.filename || `Source ${idx + 1}`;
            const loc = getLocationLabel(cite);
            return (
              <button
                key={idx}
                onClick={() => setActiveCitationIndex(idx)}
                className={`flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-xs transition-all flex-shrink-0 ${
                  isSelected
                    ? 'bg-primary text-white font-medium shadow-md shadow-primary/20'
                    : 'bg-white/[0.04] text-muted hover:text-white hover:bg-white/[0.08]'
                }`}
              >
                <span className="truncate max-w-[140px]">{label}</span>
                <span className="text-[10px] opacity-75 font-mono">({loc})</span>
              </button>
            );
          })}
        </div>
      )}

      {/* Main Content Area */}
      <div className="flex-1 flex flex-col md:flex-row overflow-hidden bg-black/40">
        {/* Document Viewer Container */}
        <div className="flex-1 overflow-auto p-4 md:p-6 flex flex-col items-center justify-start">
          {/* PDF Viewer */}
          {sourceType === 'pdf' && (
            <div className="relative w-full max-w-4xl flex flex-col items-center">
              {pdfLoading && !pdfError && (
                <div className="flex items-center gap-2 py-12 text-muted">
                  <Loader2 className="w-5 h-5 animate-spin text-primary" />
                  <span className="text-sm">Loading PDF document...</span>
                </div>
              )}

              {pdfError ? (
                <div className="p-8 text-center flex flex-col items-center justify-center max-w-xl mx-auto gap-3">
                  <div className="flex items-center gap-2 text-amber-400 bg-amber-500/10 px-3.5 py-2 rounded-xl border border-amber-500/20 text-xs">
                    <AlertTriangle className="w-4 h-4 flex-shrink-0" />
                    <span>PDF rendering unavailable — showing retrieved evidence passage below</span>
                  </div>
                  {evidenceText && (
                    <div className="w-full text-left p-4 rounded-xl bg-white/[0.04] border border-white/10 text-xs text-white/90 leading-relaxed font-sans shadow-inner">
                      {evidenceText}
                    </div>
                  )}
                </div>
              ) : (
                <Document
                  file={pdfFileSource}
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
                  <div className="relative shadow-2xl rounded-lg overflow-hidden border border-white/10 bg-white">
                    <Page
                      pageNumber={currentPage}
                      renderTextLayer={false}
                      renderAnnotationLayer={false}
                      onLoadSuccess={({ width, height }) => {
                        setPageWidth(width);
                        setPageHeight(height);
                      }}
                      scale={scale}
                      loading={null}
                    />

                    {/* PDF Highlighting Overlay */}
                    {pageWidth > 0 && pageHeight > 0 && currentPage === targetPage && highlights.length > 0 && (
                      <div
                        className="absolute inset-0 pointer-events-none"
                        style={{
                          width: pageWidth * scale,
                          height: pageHeight * scale,
                        }}
                      >
                        {highlights.map((rect, i) => (
                          <div
                            key={i}
                            className="absolute bg-yellow-400/45 border-2 border-yellow-500 rounded-sm shadow-sm"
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
                </Document>
              )}

              {/* PDF Info Bar */}
              {!pdfError && highlights.length === 0 && (
                <div className="mt-3 flex items-center gap-1.5 text-xs text-muted bg-white/[0.04] px-3 py-1.5 rounded-xl border border-white/5">
                  <Info className="w-3.5 h-3.5 text-primary" />
                  <span>Viewing Page {currentPage}. Grounded passage is highlighted in the sidebar.</span>
                </div>
              )}

              {/* PDF Page Navigation Bar */}
              {numPages > 1 && !pdfError && (
                <div className="mt-4 flex items-center gap-3 px-4 py-2 rounded-xl bg-white/[0.06] border border-white/10 text-xs">
                  <button
                    onClick={() => setCurrentPage((p) => Math.max(p - 1, 1))}
                    disabled={currentPage <= 1}
                    className="p-1 rounded text-muted hover:text-white disabled:opacity-30"
                  >
                    <ChevronLeft className="w-4 h-4" />
                  </button>
                  <span className="text-muted">
                    Page <strong className="text-white">{currentPage}</strong> of {numPages}
                  </span>
                  <button
                    onClick={() => setCurrentPage((p) => Math.min(p + 1, numPages))}
                    disabled={currentPage >= numPages}
                    className="p-1 rounded text-muted hover:text-white disabled:opacity-30"
                  >
                    <ChevronRight className="w-4 h-4" />
                  </button>
                </div>
              )}
            </div>
          )}

          {/* Spreadsheet Viewer (Excel / CSV) */}
          {sourceType === 'spreadsheet' && (
            <div className="w-full h-full flex flex-col bg-background/50 rounded-xl border border-white/10 overflow-hidden">
              {previewLoading && (
                <div className="flex items-center justify-center h-64 text-muted gap-2">
                  <Loader2 className="w-5 h-5 animate-spin text-emerald-400" />
                  <span className="text-sm">Loading spreadsheet rows...</span>
                </div>
              )}

              {previewError && (
                <div className="p-8 text-center flex flex-col items-center justify-center max-w-xl mx-auto gap-3 my-auto">
                  <div className="flex items-center gap-2 text-amber-400 bg-amber-500/10 px-3.5 py-2 rounded-xl border border-amber-500/20 text-xs">
                    <Info className="w-4 h-4 flex-shrink-0" />
                    <span>Preview unavailable ({previewError}) — showing retrieved evidence passage below</span>
                  </div>
                  {evidenceText && (
                    <div className="w-full text-left p-4 rounded-xl bg-white/[0.04] border border-white/10 text-xs text-white/90 leading-relaxed font-mono whitespace-pre-wrap">
                      {evidenceText}
                    </div>
                  )}
                </div>
              )}

              {previewData && !previewError && (
                <>
                  {/* Sheet Tabs */}
                  {previewData.sheet_names && previewData.sheet_names.length > 1 && (
                    <div className="flex items-center gap-1 px-3 py-2 border-b border-white/10 bg-white/[0.02] overflow-x-auto">
                      {previewData.sheet_names.map((name) => (
                        <button
                          key={name}
                          onClick={() => setActiveSheet(name)}
                          className={`px-3 py-1 rounded-md text-xs font-medium transition-colors ${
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
                      <div className="flex-1 overflow-auto">
                        <table className="w-full text-left text-xs border-collapse font-mono">
                          <thead className="bg-white/[0.06] sticky top-0 z-10 border-b border-white/10">
                            <tr>
                              <th className="px-3 py-2 text-muted font-semibold w-14 text-center border-r border-white/5">#</th>
                              {headers.map((h, i) => (
                                <th key={i} className="px-3 py-2 text-white/90 font-semibold border-r border-white/5 whitespace-nowrap">
                                  {h}
                                </th>
                              ))}
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-white/5">
                            {rows.map((r, rIdx) => {
                              const isTargetRow = effectiveTargetRow && Number(r.row) === Number(effectiveTargetRow);
                              return (
                                <tr
                                  key={rIdx}
                                  ref={isTargetRow ? tableRowRef : null}
                                  className={`transition-colors ${
                                    isTargetRow
                                      ? 'bg-emerald-500/25 border-y-2 border-emerald-400 font-semibold text-white'
                                      : 'hover:bg-white/[0.02] text-white/80'
                                  }`}
                                >
                                  <td className={`px-3 py-2 text-center border-r border-white/5 ${
                                    isTargetRow ? 'text-emerald-300 font-bold bg-emerald-500/35 flex items-center justify-center gap-1' : 'text-muted'
                                  }`}>
                                    {isTargetRow && <Highlighter className="w-3 h-3 text-emerald-300" />}
                                    <span>{r.row}</span>
                                  </td>
                                  {(r.cells || []).map((cellVal, cIdx) => {
                                    const matchesCell = isCellMatchingEvidence(cellVal);
                                    return (
                                      <td
                                        key={cIdx}
                                        className={`px-3 py-2 border-r border-white/5 whitespace-nowrap ${
                                          matchesCell && isTargetRow
                                            ? 'bg-yellow-400/35 text-yellow-200 font-semibold'
                                            : matchesCell
                                            ? 'bg-yellow-400/20 text-yellow-100'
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
            <div className="w-full max-w-3xl flex flex-col gap-4">
              {previewLoading && (
                <div className="flex items-center justify-center py-12 text-muted gap-2">
                  <Loader2 className="w-5 h-5 animate-spin text-amber-400" />
                  <span className="text-sm">Loading presentation slides...</span>
                </div>
              )}

              {previewError && (
                <div className="p-8 text-center flex flex-col items-center justify-center max-w-xl mx-auto gap-3">
                  <div className="flex items-center gap-2 text-amber-400 bg-amber-500/10 px-3.5 py-2 rounded-xl border border-amber-500/20 text-xs">
                    <Info className="w-4 h-4 flex-shrink-0" />
                    <span>Presentation preview unavailable — showing retrieved evidence passage below</span>
                  </div>
                  {evidenceText && (
                    <div className="w-full text-left p-4 rounded-xl bg-white/[0.04] border border-white/10 text-xs text-white/90 leading-relaxed font-sans shadow-inner">
                      {evidenceText}
                    </div>
                  )}
                </div>
              )}

              {previewData?.slides && !previewError && (
                <div className="flex flex-col gap-4">
                  {previewData.slides
                    .filter((s) => !targetSlide || s.slide === currentSlideIndex)
                    .map((slide, idx) => (
                      <div
                        key={idx}
                        className="p-6 rounded-2xl bg-white/[0.03] border border-amber-500/30 shadow-xl"
                      >
                        <div className="flex items-center justify-between pb-3 border-b border-white/10 mb-4">
                          <span className="px-2.5 py-1 rounded-lg bg-amber-500/20 text-amber-300 font-medium text-xs">
                            Slide {slide.slide}
                          </span>
                          <h4 className="text-base font-semibold text-white">
                            <HighlightedText text={slide.title} evidence={evidenceText} />
                          </h4>
                        </div>
                        <div className="text-sm text-white/90 leading-relaxed whitespace-pre-wrap font-sans">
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
                        className="px-3 py-1.5 rounded-lg bg-white/10 text-white text-xs disabled:opacity-30"
                      >
                        Previous Slide
                      </button>
                      <span className="text-xs text-muted">
                        Slide {currentSlideIndex} of {previewData.total_slides}
                      </span>
                      <button
                        onClick={() => setCurrentSlideIndex((s) => Math.min(s + 1, previewData.total_slides))}
                        disabled={currentSlideIndex >= previewData.total_slides}
                        className="px-3 py-1.5 rounded-lg bg-white/10 text-white text-xs disabled:opacity-30"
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
              <div className="relative rounded-xl overflow-hidden border border-purple-500/30 shadow-2xl bg-black/60">
                <img
                  src={docUrl}
                  alt={activeCitation?.documentName || 'Visual Evidence'}
                  className="max-h-[70vh] object-contain"
                />
                {/* Dynamic BBox Highlighting */}
                {highlights.length > 0 && highlights.map((rect, i) => (
                  <div
                    key={i}
                    className="absolute bg-purple-500/30 border-2 border-purple-400 rounded-sm shadow-lg pointer-events-none"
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
                <div className="mt-2 flex items-center gap-1.5 text-xs text-purple-300/80 bg-purple-500/10 px-3 py-1 rounded-lg border border-purple-500/20">
                  <Info className="w-3.5 h-3.5" />
                  <span>Full image visual evidence (coordinate bounding-box unavailable)</span>
                </div>
              )}
            </div>
          )}

          {/* Document Viewer (DOCX / TXT / Markdown) */}
          {(sourceType === 'document' || sourceType === 'other') && (
            <div className="w-full max-w-3xl flex flex-col gap-4">
              {previewData?.sections ? (
                previewData.sections.map((sec, idx) => (
                  <div key={idx} className="p-5 rounded-xl bg-white/[0.03] border border-white/10">
                    <h4 className="text-sm font-semibold text-sky-300 mb-2">
                      <HighlightedText text={sec.title} evidence={evidenceText} />
                    </h4>
                    <p className="text-xs text-white/85 leading-relaxed whitespace-pre-wrap">
                      <HighlightedText text={sec.text} evidence={evidenceText} />
                    </p>
                  </div>
                ))
              ) : (
                <div className="p-5 rounded-xl bg-white/[0.03] border border-white/10">
                  <p className="text-xs text-white/85 leading-relaxed whitespace-pre-wrap">
                    <HighlightedText text={evidenceText || 'Document content loaded.'} evidence={evidenceText} />
                  </p>
                </div>
              )}
            </div>
          )}
        </div>

        {/* Evidence & Grounding Sidebar */}
        <div className="w-full md:w-80 lg:w-96 border-t md:border-t-0 md:border-l border-white/10 bg-white/[0.015] p-4 flex flex-col gap-3 overflow-y-auto">
          <div className="flex items-center gap-2 text-xs font-semibold text-white uppercase tracking-wider">
            <Info className="w-3.5 h-3.5 text-primary" />
            <span>Retrieved Evidence</span>
          </div>

          {evidenceText ? (
            <div className="p-3.5 rounded-xl bg-white/[0.04] border border-primary/20 text-xs text-white/90 leading-relaxed font-sans shadow-inner">
              <span className="block text-[10px] text-primary-light font-mono font-semibold mb-1">GROUNDED PASSAGE</span>
              {evidenceText}
            </div>
          ) : (
            <div className="p-3.5 rounded-xl bg-white/[0.02] border border-white/5 text-xs text-muted italic">
              Exact passage snippet unavailable. Displaying closest source location above.
            </div>
          )}

          {/* Location Details Card */}
          <div className="p-3 rounded-xl bg-white/[0.02] border border-white/5 flex flex-col gap-1.5 text-xs">
            <span className="text-[10px] uppercase tracking-wider text-muted font-mono">Location Details</span>
            <div className="flex justify-between text-white/80">
              <span className="text-muted">Document:</span>
              <span className="font-medium truncate max-w-[160px]" title={activeCitation?.documentName}>
                {activeCitation?.documentName || activeCitation?.filename}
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
            {(effectiveTargetRow) && (
              <div className="flex justify-between text-white/80">
                <span className="text-muted">Row:</span>
                <span className="font-mono text-emerald-400 font-bold">{effectiveTargetRow}</span>
              </div>
            )}
            {(activeCitation?.slide_number || activeCitation?.slide) && (
              <div className="flex justify-between text-white/80">
                <span className="text-muted">Slide:</span>
                <span className="font-mono text-amber-400 font-bold">{activeCitation.slide_number || activeCitation.slide}</span>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};

export default EvidenceViewer;
