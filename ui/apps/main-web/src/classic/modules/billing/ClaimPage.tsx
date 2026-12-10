import { useQuery } from "@tanstack/react-query";
import { useState, type ReactNode } from "react";
import { Link, useParams } from "react-router";

import {
  CLAIM_STATUS,
  canCorrect,
  canVoid,
  correctClaim,
  fetchAcks,
  fetchClaim,
  fetchClaimDiagnoses,
  fetchClaimHistory,
  fetchClaimLedger,
  fetchRemittances,
  FREQUENCY,
  LEDGER_KIND,
  LEVEL,
  modifiersOf,
  moveClaim,
  personMoves,
  pointersOf,
  readyClaim,
  REASON_NEEDED,
  saveClaimLine,
  scrubClaim,
  secondaryClaim,
  submitClaim,
  SUBMIT_HOW,
  voidClaim,
  writeOff,
  type ClaimDetail,
  type ClaimLine,
  type ClaimStatus,
  type SubmitHow,
} from "../../../features/billing/api";
import {
  addNote,
  APPEAL_KIND,
  APPEAL_MOVES,
  APPEAL_STATUS,
  assignClaim,
  closeNote,
  commentNote,
  fetchClaimDetails,
  fetchClaimWork,
  HOLD_KIND,
  moveAppeal,
  openAppeal,
  PLACED_BY_PERSON,
  placeHold,
  printClaim,
  releaseHold,
  saveClaimDetails,
  transferBalance,
  type Appeal,
  type AppealStatus,
  type HoldKind,
  type ClaimDetails as WorkDetails,
} from "../../../features/billing/workApi";
import { ClaimCodingPanel } from "../../../features/billing/ClaimCoding";
import { addPenalty } from "../../../features/billing/extrasApi";
import { fetchEligibility } from "../../../features/coverage/api";
import { ContextPanel } from "../../../features/intelligence";
import { downloadDocument, fetchDocuments, readBase64, saveFile, sizeText, uploadDocument } from "../../../features/documents/api";
import { messageOf } from "../../../lib/api";
import {
  Card,
  Checkbox,
  DataGrid,
  DateField,
  Dialog,
  FileUpload,
  FormGrid,
  LoadState,
  SelectField,
  StatusChip,
  Tabs,
  TextArea,
  TextField,
  useClassicAccess,
  useClassicToast,
  type GridColumn,
} from "../../components";
import { RemittanceView } from "./RemittanceView";
import { centsFrom, ErrorLine, money, optionsOf, useContacts, useOrders, usePayers, usePeople, usDate, useTenantId } from "./shared";

/**
 * The old claim page ("Claim Details" and its tabs: Payment, AR Notes, Clinical, Insurance
 * Verification, Submission, ERL, Audit / Appeal, Documents, Audit and Hold), rebuilt on
 * the new billing API.
 */

type Refresh = () => void;

/** A small form dialog: a title, fields, and Save calling `onSave`. */
function AskDialog({ title, children, onClose, onSave, saveLabel = "Save" }: { title: string; children: ReactNode; onClose: () => void; onSave: () => Promise<void>; saveLabel?: string }) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  return (
    <Dialog
      title={title}
      onClose={onClose}
      actions={
        <>
          <button
            type="button"
            className="cc-btn cc-btn-accent"
            disabled={busy}
            onClick={() => {
              setBusy(true);
              setError("");
              onSave()
                .catch((caught: unknown) => setError(messageOf(caught)))
                .finally(() => setBusy(false));
            }}
          >
            {saveLabel}
          </button>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
        </>
      }
    >
      {children}
      <ErrorLine text={error} />
    </Dialog>
  );
}

/* ---------- Claim Details ---------- */

function LineDialog({ claimId, line, onClose, onDone }: { claimId: string; line: ClaimLine; onClose: () => void; onDone: Refresh }) {
  const tenantId = useTenantId();
  const [modifiers, setModifiers] = useState(line.modifiers.join(", "));
  const [pointers, setPointers] = useState(line.diagnosis_pointers.join(", "));
  const [auth, setAuth] = useState(line.authorization_number);
  return (
    <AskDialog
      title={`Line ${line.number}: ${line.code}`}
      onClose={onClose}
      onSave={async () => {
        await saveClaimLine(tenantId, claimId, line.id, { modifiers: modifiersOf(modifiers), diagnosis_pointers: pointersOf(pointers), authorization_id: line.authorization_id, authorization_number: auth.trim() });
        onDone();
      }}
    >
      <TextField label="Modifiers" value={modifiers} onChange={(event) => setModifiers(event.target.value)} hint="Up to four, separated by commas" />
      <TextField label="Diagnosis Pointers" value={pointers} onChange={(event) => setPointers(event.target.value)} hint="For example 1, 2" />
      <TextField label="Authorization No." value={auth} onChange={(event) => setAuth(event.target.value)} />
    </AskDialog>
  );
}

/** "Add Penalty HCPC": a late or penalty fee on the claim's order, flat or a percent. */
function PenaltyDialog({ contactId, orderId, onClose, onDone }: { contactId: string; orderId: string; onClose: () => void; onDone: Refresh }) {
  const tenantId = useTenantId();
  const [basis, setBasis] = useState<"flat" | "percent">("flat");
  const [amount, setAmount] = useState("");
  const [reason, setReason] = useState("");
  return (
    <AskDialog
      title="Add Penalty HCPC"
      onClose={onClose}
      onSave={async () => {
        if (!reason.trim()) throw new Error("Give the reason.");
        if (basis === "flat") {
          const cents = centsFrom(amount);
          if (!cents || cents <= 0) throw new Error("Give the penalty amount.");
          await addPenalty(tenantId, { contact_id: contactId, order_id: orderId, basis, amount_cents: cents, reason: reason.trim() });
        } else {
          const percent = Math.round(Number(amount) * 100);
          if (!(percent > 0)) throw new Error("Give the penalty percent.");
          await addPenalty(tenantId, { contact_id: contactId, order_id: orderId, basis, percent, reason: reason.trim() });
        }
        onDone();
      }}
    >
      <SelectField
        label="Basis"
        options={[
          { value: "flat", label: "Amount($)" },
          { value: "percent", label: "Percent of the charge" },
        ]}
        value={basis}
        onChange={(event) => setBasis(event.target.value as "flat" | "percent")}
      />
      <TextField label={basis === "flat" ? "Amount($)" : "Percent"} required inputMode="decimal" value={amount} onChange={(event) => setAmount(event.target.value)} />
      <TextField label="Reason" required value={reason} onChange={(event) => setReason(event.target.value)} />
    </AskDialog>
  );
}

function ClaimDetails({ detail, assignedTo, onChanged }: { detail: ClaimDetail; assignedTo: string; onChanged: Refresh }) {
  const tenantId = useTenantId();
  const toast = useClassicToast();
  const access = useClassicAccess();
  const people = usePeople();
  const claim = detail.claim;
  const [to, setTo] = useState("");
  const [assign, setAssign] = useState(assignedTo);
  const [reason, setReason] = useState("");
  const [how, setHow] = useState<SubmitHow>("electronic");
  const [editing, setEditing] = useState<ClaimLine | null>(null);
  const [asking, setAsking] = useState<"void" | "correct" | "writeoff" | null>(null);
  const [askReason, setAskReason] = useState("");
  const [askAmount, setAskAmount] = useState("");
  const [busy, setBusy] = useState(false);
  const [penalty, setPenalty] = useState(false);
  const canChange = access.canWrite("billing.claims.change");
  const answer = useQuery({ queryKey: ["classic", "billing", "claim-details", tenantId, claim.id], retry: false, queryFn: () => fetchClaimDetails(tenantId, claim.id) });
  const [details, setDetails] = useState<WorkDetails | null>(null);
  if (!details && answer.data) setDetails(answer.data.details);
  const kept = answer.data?.details;
  const changed = Boolean(details && kept && JSON.stringify(details) !== JSON.stringify(kept));
  const put = (change: Partial<WorkDetails>) => setDetails((now) => (now ? { ...now, ...change } : now));
  const choices = (map: Record<string, string> | undefined) => Object.entries(map ?? {}).map(([value, label]) => ({ value, label }));
  const yesNo = [
    { value: "no", label: "No" },
    { value: "yes", label: "Yes" },
  ];

  const run = async (what: () => Promise<unknown>, done: string) => {
    setBusy(true);
    try {
      await what();
      toast.success(done);
      onChanged();
    } catch (caught) {
      toast.error(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  const save = async () => {
    if (to && REASON_NEEDED.has(to) && !reason.trim()) {
      toast.error("Give the reason for this status.");
      return;
    }
    await run(async () => {
      if (details && changed) await saveClaimDetails(tenantId, claim.id, details);
      if (to) await moveClaim(tenantId, claim.id, to as ClaimStatus, reason);
      if (assign !== assignedTo) await assignClaim(tenantId, claim.id, assign || null);
    }, "Claim saved successfully.");
    void answer.refetch().then((found) => found.data && setDetails(found.data.details));
    setTo("");
    setReason("");
  };

  return (
    <div>
      <h3 className="cb-section">Claim Details</h3>
      <FormGrid>
        <SelectField
          label="Claim Status"
          disabled={!canChange}
          placeholder={CLAIM_STATUS[claim.status] ?? claim.status}
          options={personMoves(claim.status).map((value) => ({ value, label: CLAIM_STATUS[value] ?? value }))}
          value={to}
          onChange={(event) => setTo(event.target.value)}
        />
        <SelectField label="Assign To" disabled={!canChange} placeholder="Unassigned" options={people.options} value={assign} onChange={(event) => setAssign(event.target.value)} />
        <DateField label="Date Needed" disabled={!canChange || !details} value={details?.date_needed ?? ""} onChange={(event) => put({ date_needed: event.target.value || null })} />
        {to && REASON_NEEDED.has(to) ? <TextField label="Reason" required value={reason} onChange={(event) => setReason(event.target.value)} /> : null}
      </FormGrid>

      <h3 className="cb-section">Product Details</h3>
      <table className="cb-lines">
        <thead>
          <tr>
            <th>#</th>
            <th>HCPCS</th>
            <th>Modifiers</th>
            <th className="cb-num">Units</th>
            <th>DOS From</th>
            <th>DOS To</th>
            <th>Rental Month</th>
            <th>Pointers</th>
            <th>Auth No.</th>
            <th className="cb-num">Charge($)</th>
            <th>Action</th>
          </tr>
        </thead>
        <tbody>
          {detail.lines.map((line) => (
            <tr key={line.id}>
              <td>{line.number}</td>
              <td>{line.code}</td>
              <td>{line.modifiers.join(" ")}</td>
              <td className="cb-num">{line.units}</td>
              <td>{usDate(line.service_from)}</td>
              <td>{usDate(line.service_to)}</td>
              <td>{line.rental_month ?? ""}</td>
              <td>{line.diagnosis_pointers.join(", ")}</td>
              <td>{line.authorization_number}</td>
              <td className="cb-num">{money(line.amount_cents, claim.currency)}</td>
              <td>
                {canChange && ["draft", "rejected"].includes(claim.status) ? (
                  <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setEditing(line)}>
                    Edit
                  </button>
                ) : null}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <p>
        {access.canWrite("billing.payments.post") ? (
          <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setPenalty(true)}>
            Add Penalty HCPC
          </button>
        ) : null}
      </p>

      <h3 className="cb-section">General Information</h3>
      <FormGrid>
        <SelectField
          label="Audit Status"
          disabled={!canChange || !details}
          options={choices(answer.data?.audit_statuses)}
          value={details?.audit_status ?? ""}
          onChange={(event) => put({ audit_status: event.target.value })}
        />
        <TextField label="Correction Type" disabled value={FREQUENCY[claim.frequency] ?? claim.frequency} />
        <SelectField
          label="Correction/Void Reason Type"
          disabled={!canChange || !details}
          options={choices(answer.data?.void_reason_types)}
          value={details?.void_reason_type ?? ""}
          onChange={(event) => put({ void_reason_type: event.target.value })}
        />
        <TextField label="Payor Claim ID" disabled value={claim.payer_claim_number} />
        <SelectField
          label="Delay Reason"
          disabled={!canChange || !details}
          options={choices(answer.data?.delay_reasons)}
          value={details?.delay_reason ?? ""}
          onChange={(event) => put({ delay_reason: event.target.value })}
        />
        <TextField label="BOX 10D" maxLength={19} disabled={!canChange || !details} value={details?.box_10d ?? ""} onChange={(event) => put({ box_10d: event.target.value })} />
        <TextField label="BOX 10" maxLength={80} disabled={!canChange || !details} value={details?.box_10 ?? ""} onChange={(event) => put({ box_10: event.target.value })} />
        <TextField label="BOX 24Ia" maxLength={2} disabled={!canChange || !details} value={details?.box_24ia ?? ""} onChange={(event) => put({ box_24ia: event.target.value })} />
        <TextField label="BOX 24Jb" maxLength={17} disabled={!canChange || !details} value={details?.box_24jb ?? ""} onChange={(event) => put({ box_24jb: event.target.value })} />
        <SelectField
          label="Include eClaims Attachment"
          disabled={!canChange || !details}
          options={yesNo}
          value={details?.eclaims_attachment ? "yes" : "no"}
          onChange={(event) => put({ eclaims_attachment: event.target.value === "yes" })}
        />
        <TextField label="Attachment ID" maxLength={50} disabled={!canChange || !details} value={details?.attachment_id ?? ""} onChange={(event) => put({ attachment_id: event.target.value })} />
        <SelectField label="Submission" options={optionsOf(SUBMIT_HOW)} value={how} onChange={(event) => setHow(event.target.value as SubmitHow)} />
        <SelectField
          label="Set Amount to Zero Once Void"
          disabled={!canChange || !details}
          options={yesNo}
          value={details?.zero_on_void ? "yes" : "no"}
          onChange={(event) => put({ zero_on_void: event.target.value === "yes" })}
        />
      </FormGrid>
      <Checkbox label="Letter of Protection (LOP)" disabled={!canChange || !details} checked={details?.lop ?? false} onChange={(event) => put({ lop: event.target.checked })} />
      <TextArea label="Notes" maxLength={2000} disabled={!canChange || !details} value={details?.notes ?? ""} onChange={(event) => put({ notes: event.target.value })} />
      {answer.data?.updated_at ? (
        <p>
          Last changed by {people.name(answer.data.updated_by)} on {usDate(answer.data.updated_at)}
        </p>
      ) : null}

      {claim.findings.length ? (
        <>
          <h3 className="cb-section">Validation Errors</h3>
          <ul>
            {claim.findings.map((finding, index) => (
              <li key={`${finding.key}-${index}`}>
                <strong>{finding.label}</strong>
                {finding.line ? ` (line ${finding.line})` : ""}: {finding.detail}
              </li>
            ))}
          </ul>
        </>
      ) : null}

      <div className="cb-footer" style={{ flexWrap: "wrap" }}>
        {canChange ? (
          <>
            <button type="button" className="cc-btn cc-btn-stroked" disabled={busy} onClick={() => void run(() => scrubClaim(tenantId, claim.id), "Claim scrubbed.")}>
              Scrub
            </button>
            {claim.status === "draft" || claim.status === "rejected" ? (
              <button type="button" className="cc-btn cc-btn-stroked" disabled={busy} onClick={() => void run(() => readyClaim(tenantId, claim.id), "Claim is ready.")}>
                Ready
              </button>
            ) : null}
            {claim.status === "ready" && access.canWrite("billing.claims.submit") ? (
              <button type="button" className="cc-btn cc-btn-accent" disabled={busy} onClick={() => void run(() => submitClaim(tenantId, claim.id, how), "Claim submitted.")}>
                Submit
              </button>
            ) : null}
            <button type="button" className="cc-btn cc-btn-stroked" disabled={busy} onClick={() => void run(() => printClaim(tenantId, claim.id, { data_only: true }), "Claim preview saved to the claim's documents.")}>
              Claim Preview
            </button>
            {canVoid(claim.status) ? (
              <button type="button" className="cc-btn cc-btn-warn" disabled={busy} onClick={() => setAsking("void")}>
                Claim Void
              </button>
            ) : null}
            {canCorrect(claim.status) ? (
              <button type="button" className="cc-btn cc-btn-stroked" disabled={busy} onClick={() => setAsking("correct")}>
                Claim Correction
              </button>
            ) : null}
            {claim.level === "P" && ["paid", "partly_paid", "denied"].includes(claim.status) ? (
              <button type="button" className="cc-btn cc-btn-stroked" disabled={busy} onClick={() => void run(() => secondaryClaim(tenantId, claim.id), "Secondary claim made.")}>
                Secondary Claim
              </button>
            ) : null}
          </>
        ) : null}
        <Link className="cc-btn cc-btn-stroked" to={`/classic/dashboard/user/orders/${claim.order_id}`}>
          Claim Order Edit
        </Link>
        {canChange ? (
          <>
            <button type="button" className="cc-btn cc-btn-accent" disabled={busy || (!to && assign === assignedTo && !changed)} onClick={() => void save()}>
              Save
            </button>
            <button type="button" className="cc-btn cc-btn-stroked" disabled={busy} onClick={() => void run(() => printClaim(tenantId, claim.id, { data_only: false }), "Claim printed to the claim's documents.")}>
              Print
            </button>
          </>
        ) : null}
        {access.canWrite("billing.payments.post") && detail.balance_cents > 0 ? (
          <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setAsking("writeoff")}>
            Write Off
          </button>
        ) : null}
      </div>
      {penalty ? (
        <PenaltyDialog
          contactId={claim.contact_id}
          orderId={claim.order_id}
          onClose={() => setPenalty(false)}
          onDone={() => {
            setPenalty(false);
            toast.success("Penalty added to the order's fees.");
            onChanged();
          }}
        />
      ) : null}
      {editing ? (
        <LineDialog
          claimId={claim.id}
          line={editing}
          onClose={() => setEditing(null)}
          onDone={() => {
            setEditing(null);
            onChanged();
          }}
        />
      ) : null}
      {asking ? (
        <AskDialog
          title={asking === "void" ? "Claim Void" : asking === "correct" ? "Claim Correction" : "Write Off"}
          onClose={() => setAsking(null)}
          onSave={async () => {
            if (!askReason.trim()) throw new Error("Give the reason.");
            if (asking === "void") await voidClaim(tenantId, claim.id, askReason.trim());
            else if (asking === "correct") await correctClaim(tenantId, claim.id, askReason.trim());
            else {
              const cents = centsFrom(askAmount);
              if (!cents || cents <= 0) throw new Error("Give the amount to write off.");
              await writeOff(tenantId, claim.id, cents, askReason.trim());
            }
            setAsking(null);
            setAskReason("");
            setAskAmount("");
            toast.success("Saved successfully.");
            onChanged();
          }}
        >
          {asking === "writeoff" ? <TextField label="Amount($)" required inputMode="decimal" value={askAmount} onChange={(event) => setAskAmount(event.target.value)} hint={`Balance ${money(detail.balance_cents, claim.currency)}`} /> : null}
          <TextField label="Reason" required value={askReason} onChange={(event) => setAskReason(event.target.value)} />
        </AskDialog>
      ) : null}
    </div>
  );
}

/* ---------- Payment ---------- */

function PaymentTab({ claimId, currency, onChanged }: { claimId: string; currency: string; onChanged: Refresh }) {
  const tenantId = useTenantId();
  const toast = useClassicToast();
  const access = useClassicAccess();
  const [moving, setMoving] = useState(false);
  const [direction, setDirection] = useState<"to_patient" | "to_insurance">("to_patient");
  const [amount, setAmount] = useState("");
  const [reason, setReason] = useState("");
  const ledger = useQuery({ queryKey: ["classic", "billing", "claim-ledger", tenantId, claimId], retry: false, queryFn: () => fetchClaimLedger(tenantId, claimId) });
  return (
    <LoadState loading={ledger.isPending} error={ledger.error} onRetry={() => void ledger.refetch()}>
      <table className="cb-lines">
        <thead>
          <tr>
            <th>Date</th>
            <th>Transaction</th>
            <th>Party</th>
            <th>Adjustment Code</th>
            <th className="cb-num">Amount($)</th>
            <th>Note</th>
          </tr>
        </thead>
        <tbody>
          {(ledger.data?.rows ?? []).map((row) => (
            <tr key={row.id}>
              <td>{usDate(row.at)}</td>
              <td>{LEDGER_KIND[row.kind] ?? row.kind}</td>
              <td>{row.party}</td>
              <td>{row.group_code ? `${row.group_code}-${row.reason_code}` : ""}</td>
              <td className="cb-num">{money(row.amount_cents, row.currency)}</td>
              <td>{row.note}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <p>
        <strong>Balance($): {money(ledger.data?.balance_cents, currency)}</strong>
      </p>
      {access.canWrite("billing.payments.post") ? (
        <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setMoving(true)}>
          Transfer Balance
        </button>
      ) : null}
      {moving ? (
        <AskDialog
          title="Transfer Balance"
          onClose={() => setMoving(false)}
          onSave={async () => {
            const cents = centsFrom(amount);
            if (!cents || cents <= 0) throw new Error("Give the amount.");
            if (!reason.trim()) throw new Error("Give the reason.");
            await transferBalance(tenantId, claimId, direction, cents, reason.trim());
            setMoving(false);
            toast.success("Balance moved.");
            void ledger.refetch();
            onChanged();
          }}
        >
          <SelectField
            label="Transfer To"
            options={[
              { value: "to_patient", label: "Patient" },
              { value: "to_insurance", label: "Insurance" },
            ]}
            value={direction}
            onChange={(event) => setDirection(event.target.value as "to_patient" | "to_insurance")}
          />
          <TextField label="Amount($)" required inputMode="decimal" value={amount} onChange={(event) => setAmount(event.target.value)} />
          <TextField label="Reason" required value={reason} onChange={(event) => setReason(event.target.value)} />
        </AskDialog>
      ) : null}
    </LoadState>
  );
}

/* ---------- AR Notes ---------- */

function NotesTab({ claimId, work, onChanged }: { claimId: string; work: Awaited<ReturnType<typeof fetchClaimWork>>; onChanged: Refresh }) {
  const tenantId = useTenantId();
  const toast = useClassicToast();
  const access = useClassicAccess();
  const people = usePeople();
  const [text, setText] = useState("");
  const [followUp, setFollowUp] = useState("");
  const [comment, setComment] = useState<Record<string, string>>({});
  const canChange = access.canWrite("billing.claims.change");
  const act = async (what: () => Promise<unknown>) => {
    try {
      await what();
      onChanged();
    } catch (caught) {
      toast.error(messageOf(caught));
    }
  };
  return (
    <div>
      {canChange ? (
        <Card title="Add Note">
          <TextArea label="Note" required value={text} onChange={(event) => setText(event.target.value)} />
          <DateField label="Date Needed" value={followUp} onChange={(event) => setFollowUp(event.target.value)} />
          <button
            type="button"
            className="cc-btn cc-btn-accent"
            disabled={!text.trim()}
            onClick={() =>
              void act(async () => {
                await addNote(tenantId, claimId, text.trim(), followUp);
                setText("");
                setFollowUp("");
                toast.success("Note added.");
              })
            }
          >
            Save
          </button>
        </Card>
      ) : null}
      {work.notes.length === 0 ? <p>No notes.</p> : null}
      {work.notes.map((note) => (
        <Card key={note.id} title={`${usDate(note.created_at)} ${people.name(note.created_by) || note.by_module}`}>
          <p style={{ whiteSpace: "pre-wrap" }}>{note.text}</p>
          <p>
            Note Status: <StatusChip status={note.status} /> {note.follow_up_on ? `Date Needed: ${usDate(note.follow_up_on)}` : ""}
          </p>
          {note.comments.map((item) => (
            <p key={item.id} style={{ marginLeft: 16 }}>
              {usDate(item.at)} {people.name(item.by_user)}: {item.text}
            </p>
          ))}
          {canChange && note.status !== "closed" ? (
            <div className="cb-toolbar">
              <input aria-label="Comment" placeholder="Comment" value={comment[note.id] ?? ""} onChange={(event) => setComment({ ...comment, [note.id]: event.target.value })} />
              <button
                type="button"
                className="cc-btn cc-btn-stroked"
                disabled={!(comment[note.id] ?? "").trim()}
                onClick={() =>
                  void act(async () => {
                    await commentNote(tenantId, note.id, (comment[note.id] ?? "").trim());
                    setComment({ ...comment, [note.id]: "" });
                  })
                }
              >
                Comment
              </button>
              <button type="button" className="cc-btn cc-btn-stroked" onClick={() => void act(() => closeNote(tenantId, note.id))}>
                Close Note
              </button>
            </div>
          ) : null}
        </Card>
      ))}
    </div>
  );
}

/* ---------- Clinical ---------- */

function ClinicalTab({ claimId }: { claimId: string }) {
  const tenantId = useTenantId();
  const [shown, setShown] = useState(false);
  const diagnoses = useQuery({ queryKey: ["classic", "billing", "claim-diagnoses", tenantId, claimId], enabled: shown, retry: false, queryFn: () => fetchClaimDiagnoses(tenantId, claimId) });
  if (!shown) {
    return (
      <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setShown(true)}>
        Show Diagnoses
      </button>
    );
  }
  return (
    <LoadState loading={diagnoses.isPending} error={diagnoses.error}>
      <ol>
        {(diagnoses.data ?? []).map((code, index) => (
          <li key={`${code}-${index}`}>{code}</li>
        ))}
      </ol>
    </LoadState>
  );
}

/* ---------- Submission ---------- */

function SubmissionTab({ claimId, work }: { claimId: string; work: Awaited<ReturnType<typeof fetchClaimWork>> }) {
  const tenantId = useTenantId();
  const people = usePeople();
  const acks = useQuery({ queryKey: ["classic", "billing", "claim-acks", tenantId, claimId], retry: false, queryFn: () => fetchAcks(tenantId, claimId) });
  return (
    <div>
      <h3 className="cb-section">Responses</h3>
      <LoadState loading={acks.isPending} error={acks.error}>
        <table className="cb-lines">
          <thead>
            <tr>
              <th>Interchange Date/Time</th>
              <th>Status</th>
              <th>Payer Claim ID</th>
              <th>Codes</th>
              <th>Response</th>
            </tr>
          </thead>
          <tbody>
            {(acks.data ?? []).map((ack, index) => (
              <tr key={index}>
                <td>{new Date(ack.at).toLocaleString()}</td>
                <td>{ack.state}</td>
                <td>{ack.payer_claim_number}</td>
                <td>{ack.codes.join(", ")}</td>
                <td>{ack.message}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </LoadState>
      <h3 className="cb-section">Printed</h3>
      <table className="cb-lines">
        <thead>
          <tr>
            <th>Form</th>
            <th>Printed</th>
            <th>By</th>
            <th>Pages</th>
            <th>Data Only</th>
          </tr>
        </thead>
        <tbody>
          {work.prints.map((print) => (
            <tr key={print.id}>
              <td>{print.form_label}</td>
              <td>{usDate(print.printed_at)}</td>
              <td>{people.name(print.printed_by)}</td>
              <td>{print.pages}</td>
              <td>{print.data_only ? "Yes" : "No"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/* ---------- Audit / Appeal ---------- */

function AppealTab({ detail, appeals, onChanged }: { detail: ClaimDetail; appeals: Appeal[]; onChanged: Refresh }) {
  const tenantId = useTenantId();
  const toast = useClassicToast();
  const access = useClassicAccess();
  const [adding, setAdding] = useState(false);
  const [kind, setKind] = useState<"appeal" | "audit">("audit");
  const [level, setLevel] = useState("1");
  const [reason, setReason] = useState("");
  const [reference, setReference] = useState("");
  const [due, setDue] = useState("");
  const [auditedOn, setAuditedOn] = useState("");
  const [classification, setClassification] = useState("");
  const [dmeMac, setDmeMac] = useState("");
  const [caseId, setCaseId] = useState("");
  const [amounts, setAmounts] = useState<Record<string, string>>({});
  const [moving, setMoving] = useState<{ appeal: Appeal; to: AppealStatus } | null>(null);
  const [outcome, setOutcome] = useState("");
  const [recovered, setRecovered] = useState("");
  const canChange = access.canWrite("billing.claims.change");
  return (
    <div>
      <table className="cb-lines">
        <thead>
          <tr>
            <th>Audit Type</th>
            <th>Level</th>
            <th>Date Received</th>
            <th>Audit Due Date</th>
            <th>Claim Control Number</th>
            <th>Date Submitted</th>
            <th>Insurance Response Date</th>
            <th>Audit Resolution</th>
            <th className="cb-num">Disputed($)</th>
            <th>Action</th>
          </tr>
        </thead>
        <tbody>
          {appeals.map((appeal) => (
            <tr key={appeal.id}>
              <td>{APPEAL_KIND[appeal.kind] ?? appeal.kind}</td>
              <td>{appeal.level}</td>
              <td>{usDate(appeal.opened_on)}</td>
              <td>{usDate(appeal.due_on)}</td>
              <td>{appeal.reference}</td>
              <td>{usDate(appeal.sent_on)}</td>
              <td>{usDate(appeal.decided_on)}</td>
              <td>
                {APPEAL_STATUS[appeal.status]} {appeal.outcome}
              </td>
              <td className="cb-num">{money(appeal.disputed_cents)}</td>
              <td>
                {canChange
                  ? APPEAL_MOVES[appeal.status].map((to) => (
                      <button key={to} type="button" className="cc-btn cc-btn-stroked" onClick={() => setMoving({ appeal, to })}>
                        {APPEAL_STATUS[to]}
                      </button>
                    ))
                  : null}
              </td>
            </tr>
          ))}
          {!appeals.length ? (
            <tr>
              <td colSpan={10}>No audits or appeals.</td>
            </tr>
          ) : null}
        </tbody>
      </table>
      {canChange ? (
        <p>
          <button type="button" className="cc-btn cc-btn-accent" onClick={() => setAdding(true)}>
            Add
          </button>
        </p>
      ) : null}
      {adding ? (
        <AskDialog
          title="Audit / Appeal"
          onClose={() => setAdding(false)}
          onSave={async () => {
            const items = detail.lines
              .map((line) => ({ claim_line_id: line.id, amount_cents: centsFrom(amounts[line.id] ?? "") ?? 0 }))
              .filter((item) => item.amount_cents > 0);
            if (!reason.trim()) throw new Error("Give the reason.");
            await openAppeal(tenantId, detail.claim.id, {
              kind,
              level: Number(level) || 1,
              reason: reason.trim(),
              reference: reference.trim(),
              due_on: due || null,
              audited_on: auditedOn || null,
              classification: classification.trim(),
              dme_mac: dmeMac.trim(),
              case_id: caseId.trim(),
              items,
            });
            setAdding(false);
            toast.success("Saved successfully.");
            onChanged();
          }}
        >
          <FormGrid>
            <SelectField label="Audit Type" options={optionsOf(APPEAL_KIND)} value={kind} onChange={(event) => setKind(event.target.value as "appeal" | "audit")} />
            <TextField label="Level" inputMode="numeric" value={level} onChange={(event) => setLevel(event.target.value)} />
            <TextField label="Claim Control Number" value={reference} onChange={(event) => setReference(event.target.value)} />
            <DateField label="Audit Due Date" value={due} onChange={(event) => setDue(event.target.value)} />
            <DateField label="Date of Audit" value={auditedOn} onChange={(event) => setAuditedOn(event.target.value)} />
            <TextField label="Classification" value={classification} onChange={(event) => setClassification(event.target.value)} />
            <TextField label="DME MAC" value={dmeMac} onChange={(event) => setDmeMac(event.target.value)} />
            <TextField label="Case ID" value={caseId} onChange={(event) => setCaseId(event.target.value)} />
          </FormGrid>
          <TextField label="Reason" required value={reason} onChange={(event) => setReason(event.target.value)} />
          <table className="cb-lines">
            <thead>
              <tr>
                <th>HCPCS</th>
                <th className="cb-num">Charge($)</th>
                <th>Disputed($)</th>
              </tr>
            </thead>
            <tbody>
              {detail.lines.map((line) => (
                <tr key={line.id}>
                  <td>{line.code}</td>
                  <td className="cb-num">{money(line.amount_cents)}</td>
                  <td>
                    <input aria-label={`Disputed for ${line.code}`} inputMode="decimal" value={amounts[line.id] ?? ""} onChange={(event) => setAmounts({ ...amounts, [line.id]: event.target.value })} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </AskDialog>
      ) : null}
      {moving ? (
        <AskDialog
          title={`Move to ${APPEAL_STATUS[moving.to]}`}
          onClose={() => setMoving(null)}
          onSave={async () => {
            const cents = centsFrom(recovered);
            await moveAppeal(tenantId, moving.appeal.id, { to: moving.to, ...(outcome.trim() ? { outcome: outcome.trim() } : {}), ...(cents ? { recovered_cents: cents } : {}) });
            setMoving(null);
            setOutcome("");
            setRecovered("");
            onChanged();
          }}
        >
          <TextField label="Audit Resolution" value={outcome} onChange={(event) => setOutcome(event.target.value)} />
          {["won", "partly_won"].includes(moving.to) ? <TextField label="Recovered($)" inputMode="decimal" value={recovered} onChange={(event) => setRecovered(event.target.value)} /> : null}
        </AskDialog>
      ) : null}
    </div>
  );
}

/* ---------- Hold ---------- */

function HoldTab({ claimId, work, onChanged }: { claimId: string; work: Awaited<ReturnType<typeof fetchClaimWork>>; onChanged: Refresh }) {
  const tenantId = useTenantId();
  const toast = useClassicToast();
  const access = useClassicAccess();
  const people = usePeople();
  const [kind, setKind] = useState<HoldKind>("manual");
  const [reason, setReason] = useState("");
  const [until, setUntil] = useState("");
  const [releasing, setReleasing] = useState<string | null>(null);
  const [releaseReason, setReleaseReason] = useState("");
  const canChange = access.canWrite("billing.claims.change");
  return (
    <div>
      <table className="cb-lines">
        <thead>
          <tr>
            <th>Hold</th>
            <th>Hold Date</th>
            <th>Hold By</th>
            <th>Hold Note</th>
            <th>Hold Until</th>
            <th>Unhold By</th>
            <th>Unhold Date</th>
            <th>Unhold Note</th>
            <th>Action</th>
          </tr>
        </thead>
        <tbody>
          {work.holds.map((hold) => (
            <tr key={hold.id}>
              <td>{hold.label || HOLD_KIND[hold.kind]}</td>
              <td>{new Date(hold.placed_at).toLocaleString()}</td>
              <td>{people.name(hold.placed_by) || hold.by_module}</td>
              <td>{hold.reason}</td>
              <td>{usDate(hold.until)}</td>
              <td>{people.name(hold.released_by)}</td>
              <td>{hold.released_at ? new Date(hold.released_at).toLocaleString() : ""}</td>
              <td>{hold.release_reason}</td>
              <td>
                {canChange && hold.active ? (
                  <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setReleasing(hold.id)}>
                    Unhold
                  </button>
                ) : null}
              </td>
            </tr>
          ))}
          {!work.holds.length ? (
            <tr>
              <td colSpan={9}>No holds.</td>
            </tr>
          ) : null}
        </tbody>
      </table>
      {canChange ? (
        <Card title="Hold">
          <FormGrid>
            <SelectField label="Hold Type" options={PLACED_BY_PERSON.map((value) => ({ value, label: HOLD_KIND[value] }))} value={kind} onChange={(event) => setKind(event.target.value as HoldKind)} />
            <DateField label="Hold Until" value={until} onChange={(event) => setUntil(event.target.value)} />
          </FormGrid>
          <TextArea label="Hold Note" required value={reason} onChange={(event) => setReason(event.target.value)} />
          <button
            type="button"
            className="cc-btn cc-btn-accent"
            disabled={!reason.trim()}
            onClick={() =>
              void placeHold(tenantId, claimId, { kind, reason: reason.trim(), until: until || null })
                .then(() => {
                  setReason("");
                  setUntil("");
                  toast.success("Hold placed.");
                  onChanged();
                })
                .catch((caught: unknown) => toast.error(messageOf(caught)))
            }
          >
            Save
          </button>
        </Card>
      ) : null}
      {releasing ? (
        <AskDialog
          title="Unhold"
          onClose={() => setReleasing(null)}
          onSave={async () => {
            await releaseHold(tenantId, claimId, releasing, releaseReason.trim());
            setReleasing(null);
            setReleaseReason("");
            onChanged();
          }}
        >
          <TextArea label="Unhold Note" value={releaseReason} onChange={(event) => setReleaseReason(event.target.value)} />
        </AskDialog>
      ) : null}
    </div>
  );
}

/* ---------- Audit (history) ---------- */

function HistoryTab({ claimId }: { claimId: string }) {
  const tenantId = useTenantId();
  const people = usePeople();
  const history = useQuery({ queryKey: ["classic", "billing", "claim-history", tenantId, claimId], retry: false, queryFn: () => fetchClaimHistory(tenantId, claimId) });
  return (
    <LoadState loading={history.isPending} error={history.error}>
      <table className="cb-lines">
        <thead>
          <tr>
            <th>Date</th>
            <th>From</th>
            <th>To</th>
            <th>By</th>
            <th>Reason</th>
          </tr>
        </thead>
        <tbody>
          {(history.data ?? []).map((move, index) => (
            <tr key={index}>
              <td>{new Date(move.at).toLocaleString()}</td>
              <td>{move.from_status ? (CLAIM_STATUS[move.from_status] ?? move.from_status) : ""}</td>
              <td>{CLAIM_STATUS[move.to_status] ?? move.to_status}</td>
              <td>{people.name(move.by_user) || move.by_module}</td>
              <td>{move.reason}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </LoadState>
  );
}

/* ---------- Insurance Verification ---------- */

const yes = (value: boolean | null) => (value === null ? "" : value ? "Yes" : "No");

function VerificationTab({ contactId, policyId }: { contactId: string; policyId: string | null }) {
  const tenantId = useTenantId();
  const payers = usePayers();
  const people = usePeople();
  const results = useQuery({
    queryKey: ["classic", "billing", "claim-eligibility", tenantId, contactId, policyId],
    retry: false,
    queryFn: () => fetchEligibility(tenantId, { contact_id: contactId, ...(policyId ? { policy_id: policyId } : {}), limit: 50 }),
  });
  return (
    <LoadState loading={results.isPending} error={results.error} onRetry={() => void results.refetch()}>
      <table className="cb-lines">
        <thead>
          <tr>
            <th>Checked On</th>
            <th>Insurance</th>
            <th>Plan</th>
            <th>Status</th>
            <th>Covered</th>
            <th>In Network</th>
            <th className="cb-num">Copay($)</th>
            <th className="cb-num">Coinsurance(%)</th>
            <th className="cb-num">Deductible Left($)</th>
            <th>Reference</th>
            <th>By</th>
          </tr>
        </thead>
        <tbody>
          {(results.data?.rows ?? []).map((row) => (
            <tr key={row.id}>
              <td>{usDate(row.checked_at)}</td>
              <td>{payers.name(row.payer_id)}</td>
              <td>{row.plan_name}</td>
              <td>{row.voided ? `${row.status} (voided)` : row.status}</td>
              <td>{yes(row.covered)}</td>
              <td>{yes(row.in_network)}</td>
              <td className="cb-num">{money(row.copay_cents)}</td>
              <td className="cb-num">{row.coinsurance_percent ?? ""}</td>
              <td className="cb-num">{money(row.deductible_remaining_cents)}</td>
              <td>{row.reference || row.call_reference}</td>
              <td>{people.name(row.recorded_by) || row.source}</td>
            </tr>
          ))}
          {!(results.data?.rows ?? []).length ? (
            <tr>
              <td colSpan={11}>No insurance verification for this policy.</td>
            </tr>
          ) : null}
        </tbody>
      </table>
    </LoadState>
  );
}

/* ---------- ERL ---------- */

function ErlTab({ claimId }: { claimId: string }) {
  const tenantId = useTenantId();
  const payers = usePayers();
  const [viewing, setViewing] = useState<string | null>(null);
  const found = useQuery({
    queryKey: ["classic", "billing", "claim-erl", tenantId, claimId],
    retry: false,
    queryFn: async () => {
      const ledger = await fetchClaimLedger(tenantId, claimId);
      const ids = new Set(ledger.rows.map((row) => row.remittance_id).filter((id): id is string => Boolean(id)));
      if (!ids.size) return [];
      const remittances = await fetchRemittances(tenantId, { limit: 200 });
      return remittances.rows
        .filter((row) => ids.has(row.id))
        .map((remittance) => {
          const rows = ledger.rows.filter((row) => row.remittance_id === remittance.id);
          const paid = -rows.filter((row) => row.kind === "payer_payment" || row.kind === "takeback").reduce((sum, row) => sum + row.amount_cents, 0);
          const adjusted = -rows.filter((row) => row.kind === "contractual").reduce((sum, row) => sum + row.amount_cents, 0);
          return { remittance, paid, adjusted };
        });
    },
  });
  const rows = found.data ?? [];
  return (
    <LoadState loading={found.isPending} error={found.error} onRetry={() => void found.refetch()}>
      <table className="cb-lines">
        <thead>
          <tr>
            <th>Payment ID</th>
            <th>Payment Date</th>
            <th>Check No</th>
            <th>Payer Name</th>
            <th className="cb-num">Paid on Claim($)</th>
            <th className="cb-num">Adjusted on Claim($)</th>
            <th className="cb-num">Total Payment($)</th>
            <th>Posted Date</th>
            <th>Action</th>
          </tr>
        </thead>
        <tbody>
          {rows.map(({ remittance, paid, adjusted }) => (
            <tr key={remittance.id}>
              <td>{remittance.reference}</td>
              <td>{usDate(remittance.paid_on)}</td>
              <td>{remittance.trace_number}</td>
              <td>{payers.name(remittance.payer_id)}</td>
              <td className="cb-num">{money(paid, remittance.currency)}</td>
              <td className="cb-num">{money(adjusted, remittance.currency)}</td>
              <td className="cb-num">{money(remittance.total_cents, remittance.currency)}</td>
              <td>{usDate(remittance.posted_at)}</td>
              <td>
                <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setViewing(remittance.id)}>
                  View
                </button>
              </td>
            </tr>
          ))}
          {!rows.length ? (
            <tr>
              <td colSpan={9}>No remittances paid on this claim.</td>
            </tr>
          ) : null}
        </tbody>
      </table>
      {viewing ? (
        <Dialog
          title="View ERL Details"
          width={1100}
          onClose={() => setViewing(null)}
          actions={
            <button type="button" className="cc-btn cc-btn-stroked" onClick={() => setViewing(null)}>
              Close
            </button>
          }
        >
          <RemittanceView remittanceId={viewing} title="Payment Information" />
        </Dialog>
      ) : null}
    </LoadState>
  );
}

/* ---------- Documents ---------- */

function DocumentsTab({ claimId }: { claimId: string }) {
  const tenantId = useTenantId();
  const toast = useClassicToast();
  const access = useClassicAccess();
  const people = usePeople();
  const [busy, setBusy] = useState(false);
  const documents = useQuery({
    queryKey: ["classic", "billing", "claim-documents", tenantId, claimId],
    retry: false,
    queryFn: () => fetchDocuments(tenantId, { owner_type: "billing_claim", owner_id: claimId, limit: 100 }),
  });
  const download = async (id: string) => {
    try {
      saveFile(await downloadDocument(tenantId, id));
    } catch (caught) {
      toast.error(messageOf(caught));
    }
  };
  const upload = async (files: File[]) => {
    setBusy(true);
    let added = 0;
    for (const file of files) {
      try {
        await uploadDocument(tenantId, { owner_type: "billing_claim", owner_id: claimId, kind: "claim", title: file.name, content_type: file.type || "application/pdf", data: await readBase64(file) });
        added += 1;
      } catch (caught) {
        toast.error(`${file.name}: ${messageOf(caught)}`);
      }
    }
    setBusy(false);
    if (added) toast.success(`${added} document(s) added.`);
    void documents.refetch();
  };
  type Doc = NonNullable<typeof documents.data>["rows"][number];
  const columns: GridColumn<Doc>[] = [
    { id: "title", header: "Document Name" },
    { id: "kind", header: "Document Type" },
    { id: "received_at", header: "Date", value: (row) => usDate(row.received_at) },
    { id: "by", header: "Uploaded By", value: (row) => people.name(row.created_by) || row.source },
    { id: "size", header: "Size", value: (row) => sizeText(row.size_bytes) },
    {
      id: "action",
      header: "Action",
      sortable: false,
      filter: false,
      value: () => "",
      cell: (row) => (
        <button type="button" className="cc-btn cc-btn-stroked" onClick={() => void download(row.id)}>
          Download
        </button>
      ),
    },
  ];
  return (
    <div>
      <DataGrid
        label="Claim documents"
        columns={columns}
        rows={documents.data?.rows ?? []}
        loading={documents.isPending}
        error={documents.error ? messageOf(documents.error) : undefined}
        rowKey={(row) => row.id}
        defaultPageSize={10}
        emptyText="No documents on this claim."
      />
      {access.canWrite("documents.change") ? <FileUpload disabled={busy} onFiles={(files) => void upload(files)} accept=".pdf,.png,.jpg,.jpeg,.tif,.tiff,.txt" /> : null}
    </div>
  );
}

export function ClaimPage() {
  const { claimId = "" } = useParams();
  const tenantId = useTenantId();
  const payers = usePayers();
  const detail = useQuery({ queryKey: ["classic", "billing", "claim", tenantId, claimId], retry: false, queryFn: () => fetchClaim(tenantId, claimId) });
  const work = useQuery({ queryKey: ["classic", "billing", "claim-work", tenantId, claimId], retry: false, queryFn: () => fetchClaimWork(tenantId, claimId) });
  const contacts = useContacts([detail.data?.claim.contact_id]);
  const orders = useOrders([detail.data?.claim.order_id]);
  const refresh = () => {
    void detail.refetch();
    void work.refetch();
  };
  const found = detail.data;
  return (
    <LoadState loading={detail.isPending} error={detail.error} onRetry={() => void detail.refetch()}>
      {found ? (
        <>
          <dl className="cb-summary" aria-label="Claim summary">
            <div><dt>Claim No</dt><dd>{found.claim.number}</dd></div>
            <div><dt>Patient Name</dt><dd>{contacts.name(found.claim.contact_id)}</dd></div>
            <div><dt>Patient DOB</dt><dd>{contacts.dob(found.claim.contact_id)}</dd></div>
            <div><dt>Order #</dt><dd>{orders.get(found.claim.order_id)?.number ?? ""}</dd></div>
            <div><dt>Insurance</dt><dd>{payers.name(found.claim.payer_id)}</dd></div>
            <div><dt>Claim Type</dt><dd>{LEVEL[found.claim.level] ?? found.claim.level}</dd></div>
            <div><dt>Claim Status</dt><dd><StatusChip status={found.claim.status} label={CLAIM_STATUS[found.claim.status] ?? found.claim.status} /></dd></div>
            <div><dt>Charge($)</dt><dd>{money(found.claim.total_cents, found.claim.currency)}</dd></div>
            <div><dt>Balance($)</dt><dd>{money(found.balance_cents, found.claim.currency)}</dd></div>
            <div><dt>Physician</dt><dd>{found.claim.prescriber_name}</dd></div>
          </dl>
          <Tabs
            label="Claim"
            items={[
              { id: "details", label: "Claim Details", content: <ClaimDetails detail={found} assignedTo={work.data?.assignment?.assigned_to ?? ""} onChanged={refresh} /> },
              { id: "payment", label: "Payment", content: <PaymentTab claimId={claimId} currency={found.claim.currency} onChanged={refresh} /> },
              { id: "notes", label: "AR Notes", content: work.data ? <NotesTab claimId={claimId} work={work.data} onChanged={refresh} /> : <LoadState loading={work.isPending} error={work.error} /> },
              { id: "clinical", label: "Clinical", content: <ClinicalTab claimId={claimId} /> },
              { id: "coding", label: "Narratives & Modifiers", content: <ClaimCodingPanel claimId={claimId} onChanged={refresh} /> },
              { id: "verification", label: "Insurance Verification", content: <VerificationTab contactId={found.claim.contact_id} policyId={found.claim.policy_id ?? null} /> },
              { id: "submission", label: "Submission", content: work.data ? <SubmissionTab claimId={claimId} work={work.data} /> : <LoadState loading={work.isPending} error={work.error} /> },
              { id: "erl", label: "ERL", content: <ErlTab claimId={claimId} /> },
              { id: "appeal", label: "Audit / Appeal", content: <AppealTab detail={found} appeals={work.data?.appeals ?? []} onChanged={refresh} /> },
              { id: "documents", label: "Documents", content: <DocumentsTab claimId={claimId} /> },
              { id: "audit", label: "Audit", content: <HistoryTab claimId={claimId} /> },
              { id: "hold", label: "Hold", content: work.data ? <HoldTab claimId={claimId} work={work.data} onChanged={refresh} /> : <LoadState loading={work.isPending} error={work.error} /> },
              { id: "intelligence", label: "Connect Intelligence", content: <ContextPanel screen="claim" recordId={claimId} /> },
            ]}
          />
        </>
      ) : null}
    </LoadState>
  );
}
