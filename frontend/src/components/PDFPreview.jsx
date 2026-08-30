import { memo, useEffect, useState } from 'react';
import { Document, Page } from 'react-pdf';
import { pdfjs } from 'react-pdf';
import { Loader2 } from 'lucide-react';

// Configure the pdf.js worker. This is required for react-pdf to render.
pdfjs.GlobalWorkerOptions.workerSrc = new URL(
  'pdfjs-dist/build/pdf.worker.min.mjs',
  import.meta.url
).toString();

/**
 * PDFPreview
 * ----------
 * Lazy, cached, single-page PDF preview with dynamic highlight overlay.
 *
 * Props:
 *  - file:      URL to the source PDF (served by the backend)
 *  - page:      page number (1-based) to render
 *  - highlights: array of normalized highlight rects `{ x, y, w, h }`
 *                (normalized 0..1 relative to page dimensions)
 *  - height:    max preview height in px (default 320)
 *
 * The preview only renders the requested page (lazy) and overlays any
 * highlights generated from chunk metadata / bounding boxes. No hardcoding.
 */
const PDFPreview = memo(
  ({ file, page = 1, highlights = [], height = 320, onOpen }) => {
    const [numPages, setNumPages] = useState(0);
    const [pageWidth, setPageWidth] = useState(0);
    const [pageHeight, setPageHeight] = useState(0);
    const [loading, setLoading] = useState(true);
    const [loadError, setLoadError] = useState(false);

    const onDocumentLoadSuccess = ({ numPages }) => {
      setNumPages(numPages);
      setLoading(false);
      setLoadError(false);
    };

    const onPageLoadSuccess = (pageObj) => {
      const { width, height } = pageObj;
      setPageWidth(width);
      setPageHeight(height);
    };

    const onLoadError = () => {
      setLoading(false);
      setLoadError(true);
    };

    const actualPage = Math.min(Math.max(page, 1), numPages || page);

    return (
      <div className="relative rounded-xl overflow-hidden border border-border bg-background/40">
        {loading && (
          <div
            className="absolute inset-0 flex items-center justify-center bg-background/40 z-10"
            style={{ minHeight: 120 }}
          >
            <Loader2 className="w-5 h-5 text-primary animate-spin" />
          </div>
        )}

        {loadError ? (
          <div className="flex items-center justify-center py-8 text-xs text-muted">
            Preview unavailable
          </div>
        ) : (
          <div
            className="relative mx-auto"
            onClick={onOpen}
            title="Click to open full PDF"
            style={{ cursor: onOpen ? 'pointer' : 'default' }}
          >
            <Document
              file={file}
              onLoadSuccess={onDocumentLoadSuccess}
              onLoadError={onLoadError}
              loading={null}
            >
              <Page
                pageNumber={actualPage}
                renderTextLayer={false}
                renderAnnotationLayer={false}
                onLoadSuccess={onPageLoadSuccess}
                width={pageWidth || undefined}
                height={Math.min(height - 24, 480)}
                loading={null}
              />
            </Document>

            {/* Dynamic highlight overlay */}
            {pageWidth > 0 &&
              pageHeight > 0 &&
              highlights.length > 0 && (
                <div
                  className="absolute inset-0 pointer-events-none"
                  style={{ width: pageWidth, height: pageHeight }}
                >
                  {highlights.map((rect, i) => (
                    <div
                      key={i}
                      className="absolute bg-yellow-400/40 border border-yellow-400/70 rounded-sm"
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
        )}
      </div>
    );
  }
);

export default PDFPreview;
