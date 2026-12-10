import { useMutation, useQuery } from "@tanstack/react-query";
import { Printer } from "lucide-react";
import { useState } from "react";

import { useWorkspace } from "../../../../app/WorkspaceContext";
import { downloadDocument, saveFile } from "../../../../features/documents/api";
import { fetchFormNeeds, FORM_STATUS, printForm, signForm, voidForm, type Order, type PrintedForm } from "../../../../features/orders/api";
import { fetchOrderTypeTemplates, printOrderTypeTemplate, type TypeTemplate } from "../../../../features/orders/orderTypesApi";
import { messageOf } from "../../../../lib/api";
import { Dialog, LoadState, TextArea, TextField, useClassicToast } from "../../../components";
import { mdyTime } from "../shared/format";
import { useRefreshOrder } from "./data";
import { SignaturePad } from "./extras";

/**
 * The old "All Forms" dialog: every form the order can print. The forms the new API knows
 * for this order (its form kinds) print, sign and void through it. The client's own forms
 * (vouchers, tickets, consents and letters, set up per order type in Admin, Order Types)
 * print below them, filled from the order and filed with its documents.
 */

function SignDialog({ order, form, onClose }: { order: Order; form: PrintedForm; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshOrder();
  const [name, setName] = useState("");
  const [relation, setRelation] = useState("Self");
  const [drawing, setDrawing] = useState("");
  const sign = useMutation({
    mutationFn: () => signForm(tenant.id, order.id, form.id, { name: name.trim(), relation: relation.trim(), drawing }),
    onSuccess: () => {
      toast.success("Form signed successfully.");
      refresh();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title={`Sign ${form.title}`}
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn" disabled={!name.trim() || !drawing || sign.isPending} onClick={() => sign.mutate()}>
            Save
          </button>
        </>
      }
    >
      <TextField label="Signer Name" required value={name} onChange={(event) => setName(event.target.value)} />
      <TextField label="Relationship to Patient" value={relation} onChange={(event) => setRelation(event.target.value)} />
      <SignaturePad onChange={setDrawing} />
    </Dialog>
  );
}

function VoidDialog({ order, form, onClose }: { order: Order; form: PrintedForm; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshOrder();
  const [reason, setReason] = useState("");
  const run = useMutation({
    mutationFn: () => voidForm(tenant.id, order.id, form.id, reason.trim()),
    onSuccess: () => {
      toast.success("Form voided.");
      refresh();
      onClose();
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  return (
    <Dialog
      title={`Void ${form.title}`}
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn cc-btn-warn" disabled={!reason.trim() || run.isPending} onClick={() => run.mutate()}>
            Void
          </button>
        </>
      }
    >
      <TextArea label="Reason" required rows={3} value={reason} onChange={(event) => setReason(event.target.value)} />
    </Dialog>
  );
}

export function AllFormsDialog({ order, onClose }: { order: Order; onClose: () => void }) {
  const { tenant } = useWorkspace();
  const toast = useClassicToast();
  const refresh = useRefreshOrder();
  const [signing, setSigning] = useState<PrintedForm | null>(null);
  const [voiding, setVoiding] = useState<PrintedForm | null>(null);
  const needs = useQuery({ queryKey: ["classic", "po", "order-forms", tenant.id, order.id], retry: false, queryFn: () => fetchFormNeeds(tenant.id, order.id) });
  const print = useMutation({
    mutationFn: (kind: string) => printForm(tenant.id, order.id, kind),
    onSuccess: async (form) => {
      toast.success(`${form.title} printed and filed with the order's documents.`);
      refresh();
      try {
        const file = await downloadDocument(tenant.id, form.current_document_id);
        saveFile(file);
      } catch {
        // Filed; the download can be done from Documents.
      }
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const known = needs.data ?? [];
  const templates = useQuery({
    queryKey: ["classic", "po", "order-type-templates", tenant.id, order.id],
    retry: false,
    queryFn: () => fetchOrderTypeTemplates(tenant.id, order.id),
  });
  const printTemplate = useMutation({
    mutationFn: (template: TypeTemplate) => printOrderTypeTemplate(tenant.id, order.id, template.id),
    onSuccess: async (printed, template) => {
      toast.success(`${template.title} printed and filed with the order's documents.`);
      refresh();
      try {
        saveFile(await downloadDocument(tenant.id, printed.document_id));
      } catch {
        // Filed; the download can be done from Documents.
      }
    },
    onError: (caught) => toast.error(messageOf(caught)),
  });
  const others = (templates.data ?? []).filter((template) => template.active);
  return (
    <Dialog
      title="All Forms"
      onClose={onClose}
      width={820}
      actions={
        <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
          Close
        </button>
      }
    >
      <LoadState loading={needs.isPending} error={needs.error} onRetry={() => void needs.refetch()}>
        <div className="po-forms-list">
          {known.map((need) => {
            const last = need.forms.find((form) => form.status !== "void");
            return (
              <div key={need.kind}>
                <span style={{ flex: 1 }}>
                  <strong>{need.title}</strong>
                  {need.required ? " *" : ""}
                  <br />
                  <small>{last ? `${FORM_STATUS[last.status] ?? last.status} ${mdyTime(last.printed_at)}` : "Not printed"}</small>
                </span>
                <button type="button" className="cc-icon-button" title="Print" aria-label={`Print ${need.title}`} disabled={print.isPending} onClick={() => print.mutate(need.kind)}>
                  <Printer size={16} aria-hidden />
                </button>
                {last && last.status === "printed" && need.signature ? (
                  <button type="button" className="cc-btn cc-btn-stroked po-small" onClick={() => setSigning(last)}>
                    Sign
                  </button>
                ) : null}
                {last ? (
                  <button type="button" className="cc-btn cc-btn-stroked po-small" onClick={() => setVoiding(last)}>
                    Void
                  </button>
                ) : null}
              </div>
            );
          })}
          {others.map((template) => (
            <div key={template.id}>
              <span style={{ flex: 1 }}>
                <strong>{template.title}</strong>
              </span>
              <button type="button" className="cc-icon-button" title="Print" aria-label={`Print ${template.title}`} disabled={printTemplate.isPending} onClick={() => printTemplate.mutate(template)}>
                <Printer size={16} aria-hidden />
              </button>
            </div>
          ))}
          {!needs.isPending && !templates.isPending && known.length === 0 && others.length === 0 ? <p>No forms are set up for this order type.</p> : null}

        </div>
      </LoadState>
      {signing ? <SignDialog order={order} form={signing} onClose={() => setSigning(null)} /> : null}
      {voiding ? <VoidDialog order={order} form={voiding} onClose={() => setVoiding(null)} /> : null}
    </Dialog>
  );
}
