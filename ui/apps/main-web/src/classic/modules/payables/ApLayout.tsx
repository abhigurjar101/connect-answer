import { useQuery } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, CircleDollarSign, FileInput, HandCoins, Plus, Building2, CheckCircle2 } from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";
import { Link, useLocation, useNavigate } from "react-router";

import { fetchBills, fetchPayments, fetchVendors, PAYABLE } from "../../../features/payables/api";
import { fileProblem, readPages, uploadInvoiceFile } from "../../../features/payables/invoiceApi";
import { messageOf } from "../../../lib/api";
import { Dialog, FileUpload, SelectField, TextArea, useClassicAccess, useClassicHeader } from "../../components";
import { AP, bucketOf, ErrorLine, useTenantId, useVendors, type FromFile, type InvoiceBucket } from "./shared";

/**
 * The old AP dashboard frame: a collapsable menu on the left ("Incoming Invoice" with
 * Inbox, In Review, Approval and Rejected / Deleted; then Payable, Pending Payment, Paid and
 * Facility), each with its count, and the page on the right. The title bar's "+" is
 * "Upload Invoice".
 */

interface MenuItem {
  title: string;
  to?: string;
  icon?: ReactNode;
  count?: number | undefined;
  children?: MenuItem[];
}

function useCounts() {
  const tenantId = useTenantId();
  return useQuery({
    queryKey: ["classic", "ap", "counts", tenantId],
    staleTime: 30_000,
    retry: false,
    queryFn: async () => {
      const safe = <T,>(call: Promise<T>) => call.catch(() => null);
      const [open, approved, payments, vendors] = await Promise.all([
        safe(fetchBills(tenantId, { limit: 200 }, ["entered", "matched", "void"])),
        safe(fetchBills(tenantId, { limit: 200 }, PAYABLE)),
        safe(fetchPayments(tenantId, { limit: 1, voided: "live" })),
        safe(fetchVendors(tenantId, { limit: 1 })),
      ]);
      const counts: Record<InvoiceBucket, number> = { inbox: 0, inreview: 0, approval: 0, rejected: 0 };
      for (const bill of open?.rows ?? []) {
        const bucket = bucketOf(bill);
        if (bucket) counts[bucket] += 1;
      }
      return {
        ...counts,
        payable: (approved?.rows ?? []).filter((bill) => bill.status === "approved").reduce((sum, bill) => sum + bill.lines.length, 0),
        payment: approved?.total ?? 0,
        paid: payments?.total ?? 0,
        vendor: vendors?.total ?? 0,
      };
    },
  });
}

/**
 * "Upload Invoice": the file is kept (sealed) with its pages, its waiting pages are read
 * into a draft, and the Invoice form opens with what was read for a person to check and
 * save. When reading is not set up or fails, the form opens empty with the API's answer,
 * and the bill typed there still becomes the file's.
 */
function UploadInvoice({ onClose }: { onClose: () => void }) {
  const tenantId = useTenantId();
  const navigate = useNavigate();
  const vendors = useVendors();
  const [file, setFile] = useState<File | null>(null);
  const [vendorId, setVendorId] = useState("");
  const [notes, setNotes] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const upload = async () => {
    if (!file) {
      setError("Choose the invoice file.");
      return;
    }
    const problem = fileProblem(file);
    if (problem) {
      setError(problem);
      return;
    }
    setBusy(true);
    setError("");
    try {
      const detail = await uploadInvoiceFile(tenantId, file, vendorId);
      const pages = detail.pages.filter((page) => page.status === "waiting").map((page) => page.number);
      const state: FromFile = { fileId: detail.file.id, name: detail.file.name, pages, vendorId, notes: notes.trim(), draft: null, readNote: "" };
      try {
        state.draft = await readPages(tenantId, detail.file.id, pages);
      } catch (caught) {
        state.readNote = messageOf(caught);
      }
      onClose();
      void navigate(`${AP}/apInvoice`, { state });
    } catch (caught) {
      setError(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Dialog
      title="Upload Invoice"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-accent" disabled={busy || !file} onClick={() => void upload()}>
            Upload
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      <p>The invoice is read into a bill you check before it is saved.</p>
      <FileUpload accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff" multiple={false} maxMb={20} onFiles={(files) => setFile(files[0] ?? null)} />
      <SelectField label="Facility" placeholder="Read from the invoice" options={vendors.options} value={vendorId} onChange={(event) => setVendorId(event.target.value)} />
      <TextArea label="Notes" value={notes} maxLength={1000} onChange={(event) => setNotes(event.target.value)} />
      <ErrorLine text={error} />
    </Dialog>
  );
}

export function ApLayout({ children, actions }: { children: ReactNode; actions?: ReactNode }) {
  const { pathname } = useLocation();
  const access = useClassicAccess();
  const counts = useCounts().data;
  const [open, setOpen] = useState(true);
  const [uploading, setUploading] = useState(false);
  const canAdd = access.canWrite("payables.change");
  const header = useMemo(
    () => ({
      actions: (
        <span className="cb-toolbar" style={{ margin: 0, display: "inline-flex", gap: 8 }}>
          {actions}
          {canAdd ? (
            <button type="button" className="cc-icon-button" aria-label="Upload Invoice" title="Upload Invoice" onClick={() => setUploading(true)}>
              <Plus size={18} aria-hidden />
            </button>
          ) : null}
        </span>
      ),
    }),
    [actions, canAdd],
  );
  useClassicHeader(header);

  const menu: MenuItem[] = [
    {
      title: "Incoming Invoice",
      icon: <FileInput size={18} aria-hidden />,
      children: [
        { title: "Inbox", to: `${AP}/apInbox`, count: counts?.inbox },
        { title: "In Review", to: `${AP}/apInreview`, count: counts?.inreview },
        { title: "Approval", to: `${AP}/apApproval`, count: counts?.approval },
        { title: "Rejected / Deleted", to: `${AP}/apRejected`, count: counts?.rejected },
      ],
    },
    { title: "Payable", to: `${AP}/apPayable`, icon: <CheckCircle2 size={18} aria-hidden />, count: counts?.payable },
    { title: "Pending Payment", to: `${AP}/apPayment`, icon: <HandCoins size={18} aria-hidden />, count: counts?.payment },
    { title: "Paid", to: `${AP}/apPaid`, icon: <CircleDollarSign size={18} aria-hidden />, count: counts?.paid },
    { title: "Facility", to: `${AP}/apVendor`, icon: <Building2 size={18} aria-hidden />, count: counts?.vendor },
  ];

  const link = (item: MenuItem, child = false) => (
    <Link
      key={item.title}
      to={item.to ?? AP}
      className={`ap-menu-item${child ? " ap-menu-child" : ""}`}
      aria-current={item.to && pathname.startsWith(item.to) ? "page" : undefined}
      title={item.title}
    >
      {item.icon}
      {open ? <span>{item.title}</span> : null}
      {open && item.count ? <span className="ap-count">{item.count.toLocaleString()}</span> : null}
    </Link>
  );

  return (
    <div className="ap-dashboard">
      <nav className="ap-sidebar" data-folded={!open} aria-label="AP menu">
        <button type="button" className="ap-toggle" aria-label={open ? "Collapse" : "Expand"} title={open ? "Collapse" : "Expand"} onClick={() => setOpen(!open)}>
          {open ? <ChevronLeft size={14} aria-hidden /> : <ChevronRight size={14} aria-hidden />}
        </button>
        <ul className="ap-menu">
          {menu.map((item) =>
            item.children ? (
              <li key={item.title}>
                {open ? (
                  <div className="ap-menu-title">
                    {item.icon}
                    <span>{item.title}</span>
                  </div>
                ) : (
                  link({ ...item, to: item.children[0]?.to })
                )}
                {open ? item.children.map((child) => link(child, true)) : null}
              </li>
            ) : (
              <li key={item.title}>{link(item)}</li>
            ),
          )}
        </ul>
      </nav>
      <div className="ap-content">{children}</div>
      {uploading ? <UploadInvoice onClose={() => setUploading(false)} /> : null}
    </div>
  );
}
