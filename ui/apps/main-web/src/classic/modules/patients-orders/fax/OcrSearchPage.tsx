import { useQuery } from "@tanstack/react-query";
import { Ban, ChevronDown, ChevronRight, Search } from "lucide-react";
import { useState, type ReactNode } from "react";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { fetchCasePages, fetchFaxes, fetchFaxPage, type Fax, type FaxPage } from "../../../../features/intake/api";
import { messageOf } from "../../../../lib/api";
import { Card, DataGrid, LoadState, TextField, useClassicToast, type GridColumn } from "../../../components";
import { mdyTime, words } from "../shared/format";
import "../shared/po.css";
import "./fax.css";
import { downloadFaxFile, faxNumber, pngSource } from "./faxShared";

/**
 * The old OCR Search: a list of the documents the reader has read (Status, AI Search ID,
 * AI ID, Queue ID, PDF File Path (the file as it is now, downloaded on click), Created By,
 * Created On). Opening one shows the document
 * on the left and a search over its read text on the right, by page, with the matching
 * lines highlighted. The read text comes from the intake orders made from the fax.
 */

function highlight(text: string, wanted: string): ReactNode {
  if (!wanted) return text;
  const at = text.toLowerCase().indexOf(wanted.toLowerCase());
  if (at < 0) return text;
  return (
    <>
      {text.slice(0, at)}
      <mark>{text.slice(at, at + wanted.length)}</mark>
      {highlight(text.slice(at + wanted.length), wanted)}
    </>
  );
}

function OcrView({ fax, onClose }: { fax: Fax; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const [text, setText] = useState("");
  const [wanted, setWanted] = useState("");
  const [page, setPage] = useState(1);
  const [open, setOpen] = useState<Record<number, boolean>>({});
  const caseId = fax.cases[0]?.id ?? "";
  const pages = useQuery({
    queryKey: ["classic", "po", "ocr", tenant.id, fax.id, caseId],
    enabled: Boolean(caseId),
    retry: false,
    queryFn: () => fetchCasePages(tenant.id, caseId),
  });
  const image = useQuery({
    queryKey: ["classic", "po", "fax-page", tenant.id, fax.id, fax.version ?? 0, page],
    retry: false,
    queryFn: () => fetchFaxPage(tenant.id, fax.id, page, 1000),
  });
  const own: FaxPage[] = (pages.data ?? []).filter((item) => !item.fax_id || item.fax_id === fax.id);
  const results = own.map((item) => ({
    page: item.number,
    lines: item.lines.filter((line) => !wanted || line.text.toLowerCase().includes(wanted.toLowerCase())),
  }));
  const found = results.filter((result) => result.lines.length > 0);

  return (
    <Card
      title={`AI Search ID - ${faxNumber(fax)}`}
      actions={
        <button type="button" className="cc-btn cc-btn-stroked po-small" onClick={onClose}>
          Close
        </button>
      }
    >
      <div className="po-ocr">
        <div>
          <form
            className="po-toolbar"
            onSubmit={(event) => {
              event.preventDefault();
              setWanted(text.trim());
              setOpen({});
            }}
          >
            <TextField label="Search" placeholder="Search" value={text} onChange={(event) => setText(event.target.value)} />
            <button type="submit" className="cc-icon-button" aria-label="Search" title="Search">
              <Search size={16} aria-hidden />
            </button>
            <span className="po-space" />
            <button type="button" className="cc-btn cc-btn-stroked po-small" disabled={page <= 1} onClick={() => setPage(page - 1)}>
              Previous
            </button>
            <span>
              Page {page} of {fax.page_count}
            </span>
            <button type="button" className="cc-btn cc-btn-stroked po-small" disabled={page >= fax.page_count} onClick={() => setPage(page + 1)}>
              Next
            </button>
          </form>
          <div className="po-fax-page">
            {image.data ? <img src={pngSource(image.data.image)} alt={`Page ${page}`} /> : <p className="cc-loading">{image.isPending ? "Loading…" : messageOf(image.error)}</p>}
          </div>
        </div>
        <div>
          {!caseId ? (
            <p className="cc-alert" data-tone="warning">
              No read text: no intake order has been made from this document yet.
            </p>
          ) : (
            <LoadState loading={pages.isPending} error={pages.error} onRetry={() => void pages.refetch()}>
              {found.length === 0 ? (
                <p className="cc-loading">No Data Found</p>
              ) : (
                <ul className="po-ocr-results" aria-label="Search results">
                  {results.map((result) =>
                    result.lines.length === 0 ? (
                      <li key={result.page}>
                        <span className="po-toolbar" style={{ padding: 8 }}>
                          <Ban size={14} aria-hidden /> Page No: {result.page} - no match
                        </span>
                      </li>
                    ) : (
                      <li key={result.page}>
                        <button
                          type="button"
                          aria-expanded={Boolean(open[result.page])}
                          onClick={() => {
                            setOpen((state) => ({ ...state, [result.page]: !state[result.page] }));
                            setPage(result.page);
                          }}
                        >
                          {open[result.page] ? <ChevronDown size={14} aria-hidden /> : <ChevronRight size={14} aria-hidden />}
                          Page No: {result.page} ({result.lines.length})
                        </button>
                        {open[result.page] ? (
                          <ul>
                            {result.lines.map((line, index) => (
                              <li key={index}>{highlight(line.text, wanted)}</li>
                            ))}
                          </ul>
                        ) : null}
                      </li>
                    ),
                  )}
                </ul>
              )}
            </LoadState>
          )}
        </div>
      </div>
    </Card>
  );
}

export function OcrSearchPage() {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const [chosen, setChosen] = useState<Fax | null>(null);
  const download = (fax: Fax) => void downloadFaxFile(tenant.id, fax.id).catch((caught: unknown) => toast.error(messageOf(caught)));
  const faxes = useQuery({
    queryKey: ["classic", "po", "ocr-list", tenant.id],
    retry: false,
    queryFn: () => fetchFaxes(tenant.id),
  });
  const columns: GridColumn<Fax>[] = [
    { id: "statusCd", header: "Status", width: 110, value: (fax) => words(fax.status ?? fax.state) },
    { id: "ocrSearchId", header: "AI Search ID", width: 120, value: (fax) => faxNumber(fax) },
    { id: "ocrId", header: "AI ID", value: (fax) => fax.cases.map((card) => card.number).join(", ") },
    { id: "extQueueId", header: "Queue ID", value: (fax) => fax.queue_name ?? "" },
    {
      id: "pdfFilePath",
      header: "PDF File Path",
      sortable: false,
      filter: false,
      value: (fax) => `${faxNumber(fax)}-v${fax.version ?? 1}`,
      cell: (fax) => (
        <button
          type="button"
          className="cc-link"
          style={{ border: 0, background: "none", padding: 0, color: "var(--cc-blue)", cursor: "pointer" }}
          title="Download the file"
          onClick={(event) => {
            event.stopPropagation();
            download(fax);
          }}
        >
          {faxNumber(fax)}-v{fax.version ?? 1}
        </button>
      ),
    },
    { id: "createdBy", header: "Created By", value: (fax) => fax.sender },
    { id: "createdDt", header: "Created On", width: 150, value: (fax) => mdyTime(fax.received_at) },
  ];
  return (
    <div>
      {chosen ? <OcrView key={chosen.id} fax={chosen} onClose={() => setChosen(null)} /> : null}
      <Card>
        <LoadState loading={faxes.isPending} error={faxes.error} onRetry={() => void faxes.refetch()}>
          <DataGrid label="OCR search" columns={columns} rows={faxes.data ?? []} rowKey={(fax) => fax.id} storageKey="classic.po.ocrSearch" onRowClick={setChosen} />
        </LoadState>
      </Card>
    </div>
  );
}
