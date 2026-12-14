import "pdfjs-dist/web/pdf_viewer.css";

import type { PDFDocumentProxy } from "pdfjs-dist";
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { useEffect, useRef, useState, type CSSProperties } from "react";

import { cn } from "./cn";

/**
 * Where a value was read on the page: fractions (0 to 1) of the page width and height from
 * the top-left corner, so it is independent of zoom. Document Intelligence gives polygons in
 * inches with the page size; divide by the page size to get these.
 */
export interface EvidenceBox {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface Highlight {
  id: string;
  /** One-based page number. */
  page: number;
  box: EvidenceBox;
  /** The field it backs, e.g. "Member id". The box itself is drawn only; the text layer holds the words. */
  label: string;
}

/** `url` must be same-origin or a short-lived signed link from our API, never a raw outside URL. */
// Keep `data` the same array between renders (state or useMemo): a new array reloads the document.
type Source = { url: string } | { data: Uint8Array };

/**
 * A PDF (fax) with a selectable text layer and highlight boxes for field evidence. Selecting
 * a field elsewhere sets `activeId`; the viewer scrolls that box into view and marks it.
 */
export function PdfViewer({
  source,
  highlights = [],
  activeId,
  scale = 1.25,
  label,
}: {
  source: Source;
  highlights?: Highlight[];
  activeId?: string;
  scale?: number;
  /** Names the document for screen readers, e.g. "Fax from Dr Lee, 3 pages". */
  label: string;
}) {
  const [doc, setDoc] = useState<PDFDocumentProxy | null>(null);
  const [error, setError] = useState<string | null>(null);
  const url = "url" in source ? source.url : null;
  const data = "data" in source ? source.data : null;

  useEffect(() => {
    let cancelled = false;
    let task: { destroy: () => Promise<void> } | null = null;
    setDoc(null);
    setError(null);
    void (async () => {
      try {
        // Loaded on first use: PDF.js is large and only the review screens need it.
        const pdfjs = await import("pdfjs-dist");
        pdfjs.GlobalWorkerOptions.workerSrc = workerUrl;
        if (cancelled) return;
        // PDF.js takes ownership of the bytes it is given, so it gets a copy.
        const loading = pdfjs.getDocument(url ? { url } : { data: data!.slice() });
        task = loading;
        const loaded = await loading.promise;
        if (!cancelled) setDoc(loaded);
      } catch {
        if (!cancelled) setError("The document could not be opened.");
      }
    })();
    return () => {
      cancelled = true;
      void task?.destroy();
    };
  }, [url, data]);

  useEffect(() => {
    const mark = activeId ? document.getElementById(`pdf-hl-${activeId}`) : null;
    if (!mark) return;
    // Scroll only the pane that holds the document; scrollIntoView would move the whole page.
    let pane = mark.parentElement;
    while (pane && !(pane.scrollHeight > pane.clientHeight && /auto|scroll/.test(getComputedStyle(pane).overflowY))) {
      pane = pane.parentElement;
    }
    if (!pane) return;
    const top = mark.getBoundingClientRect().top - pane.getBoundingClientRect().top + pane.scrollTop;
    pane.scrollTo({ top: top - pane.clientHeight / 2, behavior: "smooth" });
  }, [activeId, doc]);

  if (error) return <p className="kit-pdf-status" role="alert">{error}</p>;
  if (!doc) return <p className="kit-pdf-status" role="status">Loading document…</p>;
  return (
    <div className="kit-pdf" role="document" aria-label={label}>
      {Array.from({ length: doc.numPages }, (_, index) => (
        <PdfPage
          key={index}
          doc={doc}
          number={index + 1}
          scale={scale}
          highlights={highlights.filter((item) => item.page === index + 1)}
          activeId={activeId}
        />
      ))}
    </div>
  );
}

// shortcut: renders every page at once; fine for faxes (a few pages), virtualise past ~30 pages.
function PdfPage({ doc, number, scale, highlights, activeId }: { doc: PDFDocumentProxy; number: number; scale: number; highlights: Highlight[]; activeId?: string }) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const textRef = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState<{ width: number; height: number } | null>(null);

  useEffect(() => {
    let cancelled = false;
    let task: { cancel: () => void } | null = null;
    let layer: { cancel: () => void } | null = null;
    void (async () => {
      const pdfjs = await import("pdfjs-dist");
      const page = await doc.getPage(number);
      if (cancelled) return;
      const viewport = page.getViewport({ scale });
      const canvas = canvasRef.current!;
      const ratio = globalThis.devicePixelRatio || 1;
      canvas.width = Math.floor(viewport.width * ratio);
      canvas.height = Math.floor(viewport.height * ratio);
      setSize({ width: viewport.width, height: viewport.height });
      const render = page.render({
        canvas,
        viewport,
        transform: ratio === 1 ? undefined : [ratio, 0, 0, ratio, 0, 0],
      });
      task = render;
      await render.promise.catch(() => undefined);
      const container = textRef.current;
      if (cancelled || !container) return;
      container.replaceChildren();
      const textLayer = new pdfjs.TextLayer({ textContentSource: page.streamTextContent(), container, viewport });
      layer = textLayer;
      await textLayer.render();
    })().catch(() => undefined); // a page torn down mid-render (new scale, closed document) rejects
    return () => {
      cancelled = true;
      task?.cancel();
      layer?.cancel();
    };
  }, [doc, number, scale]);

  const style = { "--scale-factor": scale, "--total-scale-factor": scale, width: size?.width, height: size?.height } as CSSProperties;
  return (
    <div className="kit-pdf-page" style={style} role="group" aria-label={`Page ${number}`}>
      <canvas ref={canvasRef} className="kit-pdf-canvas" aria-hidden />
      <div ref={textRef} className="textLayer" />
      {highlights.map((item) => (
        <span
          key={item.id}
          id={`pdf-hl-${item.id}`}
          className={cn("kit-pdf-highlight", item.id === activeId && "is-active")}
          aria-hidden
          style={{
            left: `${item.box.x * 100}%`,
            top: `${item.box.y * 100}%`,
            width: `${item.box.width * 100}%`,
            height: `${item.box.height * 100}%`,
          }}
        />
      ))}
    </div>
  );
}

export { sampleHighlights, samplePdf } from "./samplePdf";
