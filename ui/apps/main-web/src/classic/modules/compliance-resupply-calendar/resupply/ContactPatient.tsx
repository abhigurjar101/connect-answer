import { useQuery } from "@tanstack/react-query";
import { CirclePlus, Trash2 } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";
import { useNavigate } from "react-router";

import { useSession } from "../../../../app/session";
import { useWorkspace } from "../../../../app/WorkspaceContext";
import {
  addCycleItem,
  cancelCycle,
  confirmCycle,
  declineCycle,
  detailInputOf,
  fetchCycleQuestions,
  notNowCycle,
  saveCycleDetail,
  type PriceLine,
  type Question,
} from "../../../../features/resupply/api";
import { messageOf } from "../../../../lib/api";
import {
  Checkbox,
  DateField,
  Dialog,
  FormGrid,
  LoadState,
  SelectField,
  TextArea,
  TextField,
  useClassicAccess,
  useClassicToast,
  useConfirm,
} from "../../../components";
import { emptyNote, NoteFields, noteErrors, type NoteDraft } from "./NoteFields";
import { addResupplyNote } from "./notesApi";
import { useManagedOrder } from "./PatientManagement";
import {
  addDaysIso,
  centsOf,
  dollarsText,
  managementPath,
  memberOptions,
  phoneText,
  todayIso,
  useCatalog,
  usePeople,
  usePrograms,
} from "./shared";

/** One product's price line as typed: dollars as text. */
export interface PriceDraft {
  manufacturer: string;
  charge: string;
  allowed: string;
  reference: string;
  special_price: boolean;
  self_pay: boolean;
}

const draftOf = (line: PriceLine | undefined, manufacturer = ""): PriceDraft => ({
  manufacturer: line?.manufacturer || manufacturer,
  charge: dollarsText(line?.charge_cents),
  allowed: dollarsText(line?.allowed_cents),
  reference: line?.reference ?? "",
  special_price: line?.special_price ?? false,
  self_pay: line?.self_pay ?? false,
});

const lineOf = (code: string, draft: PriceDraft): PriceLine => ({
  code,
  manufacturer: draft.manufacturer.trim(),
  charge_cents: centsOf(draft.charge),
  allowed_cents: centsOf(draft.allowed),
  reference: draft.reference.trim(),
  special_price: draft.special_price,
  self_pay: draft.self_pay,
});

/** The old call results offered when the patient was not reached. */
export const CALL_RESULTS = [
  { label: "Left Message", subject: "Left Message Notes", description: "Left Message." },
  {
    label: "Patient unavailable - I spoke with someone, but the patient was not there",
    subject: "Patient unavailable Notes",
    description: "Patient unavailable - I spoke with someone, but the patient was not there.",
  },
  { label: "No answer/ Unable to leave message", subject: "No answer/ Unable to leave message", description: "No answer/ Unable to leave message." },
  {
    label: "Wrong Number - I spoke with someone, but this is no longer the patient's number",
    subject: "Wrong Number Notes",
    description: "Wrong Number - I spoke with someone, but this is no longer the patient's number.",
  },
  { label: "Number no longer in service/disconnected", subject: "Disconnected Phone Notes", description: "Number no longer in service/disconnected." },
  { label: "Other", subject: "Other Notes", description: "Other" },
];

/** "No Answer" in the old Yes / No / No Answer choice: nothing is sent for it. */
const NO_ANSWER = "__none__";

interface AskedQuestion {
  setId: string;
  question: Question;
  answered: string;
}

const keyOf = (item: { setId: string; question: { key: string } }) => `${item.setId}:${item.question.key}`;

/**
 * The old Contact Patient tab: a two-step stepper. Step one picks the number called and
 * the call result: "I spoke with the patient" shows the questions; otherwise a call result
 * and its note are saved. Step two lists the products with quantities and their prices
 * (Add Product adds one from the organization's products), then Finish opens the Workflow
 * Status dialog: its Save keeps the owner, assignee and prices on the cycle and records the
 * patient's answer (the new API makes the draft order with them). Cancel Order cancels
 * the cycle.
 */
export function ContactPatient({ editFlg }: { editFlg: boolean }) {
  const { tenant } = useWorkspace();
  const { session } = useSession();
  const navigate = useNavigate();
  const toast = useClassicToast();
  const confirm = useConfirm();
  const access = useClassicAccess();
  const { cycle, contact, frozen, refresh } = useManagedOrder();
  const canChange = access.canWrite("resupply.change");
  const locked = !canChange || frozen;

  const numbers = [contact.mobile, contact.phone, contact.work_phone].filter(Boolean);
  const [step, setStep] = useState(editFlg ? 1 : 0);
  const [spoke, setSpoke] = useState(editFlg);
  const [called, setCalled] = useState(numbers.length === 1 ? numbers[0]! : "");
  const [answers, setAnswers] = useState<Record<string, string>>({});
  const [callResult, setCallResult] = useState<number | null>(null);
  const [note, setNote] = useState<NoteDraft>(emptyNote({ assignedTo: session?.user.id ?? "" }));
  const [noteProblems, setNoteProblems] = useState<Partial<Record<keyof NoteDraft, string>>>({});
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);
  const [closing, setClosing] = useState<"not_now" | "decline" | null>(null);

  const [quantities, setQuantities] = useState<Record<string, number>>(() =>
    Object.fromEntries(cycle.items.map((item) => [item.code, item.confirmed_quantity ?? item.quantity])),
  );
  const [removed, setRemoved] = useState<string[]>([]);
  const [comments, setComments] = useState("");
  const [addressChanged, setAddressChanged] = useState(false);
  const [newAddress, setNewAddress] = useState("");
  const [insuranceChanged, setInsuranceChanged] = useState(false);
  const [insuranceNote, setInsuranceNote] = useState("");
  const [finishing, setFinishing] = useState(false);
  const [adding, setAdding] = useState(false);
  const catalog = useCatalog();
  const [prices, setPrices] = useState<Record<string, PriceDraft>>(() =>
    Object.fromEntries((cycle.order_detail?.lines ?? []).map((line) => [line.code, draftOf(line)])),
  );
  const priceOf = (code: string): PriceDraft => prices[code] ?? draftOf(undefined, catalog.byCode(code)?.manufacturer ?? "");
  const [owner, setOwner] = useState(cycle.owner_id ?? "");
  const [assignee, setAssignee] = useState(cycle.assignee_id ?? "");

  const asked = useQuery({
    queryKey: ["classic", "resupply", "questions", tenant.id, cycle.id],
    retry: false,
    queryFn: () => fetchCycleQuestions(tenant.id, cycle.id),
  });
  const questions: AskedQuestion[] = (asked.data?.question_sets ?? []).flatMap((set) =>
    set.questions.map((question) => ({
      setId: set.id,
      question,
      answered: asked.data?.answers.find((answer) => answer.question_set_id === set.id && answer.key === question.key)?.answer ?? "",
    })),
  );

  useEffect(() => {
    if (!asked.data) return;
    setAnswers((current) => {
      const next = { ...current };
      for (const set of asked.data.question_sets)
        for (const question of set.questions) {
          const key = `${set.id}:${question.key}`;
          const given = asked.data.answers.find((answer) => answer.question_set_id === set.id && answer.key === question.key);
          if (given && next[key] === undefined) next[key] = given.answer;
        }
      return next;
    });
  }, [asked.data]);

  const chooseCallResult = (index: number | null) => {
    setCallResult(index);
    if (index === null) return;
    const result = CALL_RESULTS[index]!;
    const calledOn = called ? `Called on: ${phoneText(called)}, ` : "";
    setNote((current) => ({ ...current, subject: result.subject, description: `${calledOn}${result.description}` }));
  };

  const saveNote = async () => {
    const errors = noteErrors(note);
    setNoteProblems(errors);
    if (Object.keys(errors).length) return;
    setBusy(true);
    try {
      const saved = await addResupplyNote(tenant.id, { cycleId: cycle.id, ...note });
      toast.success("Saved Successfully.");
      setCallResult(null);
      await refresh();
      void navigate(managementPath(contact.id, cycle.id, `resupplyNotes/${saved.id}`));
    } catch (caught) {
      toast.error(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  const next = () => {
    if (!numbers.length) {
      toast.error("Patient contact number is not found.");
      return;
    }
    if (!called) {
      setProblem("Contact Number is Required");
      return;
    }
    const missing = questions.find((item) => item.question.required !== false && !answers[keyOf(item)]);
    if (missing) {
      setProblem("Answer is Required");
      return;
    }
    setProblem("");
    setStep(1);
  };

  const shownItems = cycle.items.filter((item) => !removed.includes(item.code));
  const totalQty = shownItems.reduce((sum, item) => sum + (quantities[item.code] ?? 0), 0);

  const finish = () => {
    const items = shownItems.map((item) => ({ code: item.code, quantity: quantities[item.code] ?? 0 }));
    if (!items.some((item) => item.quantity > 0)) {
      setProblem("Give a quantity for at least one product.");
      return;
    }
    const over = shownItems.find((item) => (quantities[item.code] ?? 0) > item.max_quantity);
    if (over) {
      setProblem(`${over.code}: at most ${over.max_quantity}.`);
      return;
    }
    if (addressChanged && !newAddress.trim()) {
      setProblem("New Address is Required");
      return;
    }
    if (insuranceChanged && !insuranceNote.trim()) {
      setProblem("Insurance Change is Required");
      return;
    }
    setProblem("");
    setFinishing(true);
  };

  const record = async (finishNote: NoteDraft) => {
    setBusy(true);
    try {
      await saveCycleDetail(tenant.id, cycle.id, {
        ...detailInputOf(cycle),
        owner_id: owner || null,
        assignee_id: assignee || null,
        lines: shownItems.map((item) => lineOf(item.code, priceOf(item.code))),
      });
      const sent = questions
        .filter((item) => !item.answered && answers[keyOf(item)] && answers[keyOf(item)] !== NO_ANSWER)
        .map((item) => ({ question_set_id: item.setId, key: item.question.key, answer: answers[keyOf(item)]! }));
      await confirmCycle(tenant.id, cycle.id, {
        items: shownItems.map((item) => ({ code: item.code, quantity: quantities[item.code] ?? 0 })),
        reference: called ? `Phone call to ${phoneText(called)}` : "Phone call",
        address_changed: addressChanged,
        new_address: newAddress,
        insurance_changed: insuranceChanged,
        insurance_note: insuranceNote,
        answers: sent,
      });
      const words = [finishNote.subject, finishNote.description, comments].map((part) => part.trim()).filter(Boolean);
      if (words.length) {
        await addResupplyNote(tenant.id, {
          cycleId: cycle.id,
          ...finishNote,
          subject: finishNote.subject || "Resupply Order Comments",
          description: [finishNote.description, comments].map((part) => part.trim()).filter(Boolean).join("\n"),
        });
      }
      toast.success("Saved Successfully.");
      setFinishing(false);
      setStep(0);
      await refresh();
    } catch (caught) {
      toast.error(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  const cancelOrder = async () => {
    if (!(await confirm({ title: "Confirmation", message: "Are you sure you want to cancel this order?", danger: true }))) return;
    setBusy(true);
    try {
      await cancelCycle(tenant.id, cycle.id, "Cancelled from Contact Patient.");
      toast.success("Resupply order cancelled.");
      await refresh();
    } catch (caught) {
      toast.error(messageOf(caught));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <section className="cc-card" aria-label="Contact Patient">
        <div className="rs-stepper">
          <span className="rs-step" aria-current={step === 0 ? "step" : undefined} data-done={step > 0}>
            <span className="rs-step-dot">1</span> Contact Patient
          </span>
          <span className="rs-step-line" />
          <span className="rs-step" aria-current={step === 1 ? "step" : undefined}>
            <span className="rs-step-dot">2</span> Products
          </span>
        </div>
        <div className="rs-step-body">
          {frozen ? (
            <div className="cc-alert" role="status">
              This resupply order is {cycle.status.replace(/_/g, " ")}; it can no longer be changed.
            </div>
          ) : null}
          {step === 0 ? (
            <>
              <div className="rs-contact-row">
                <strong>Contact Number:</strong>
                {numbers.length ? (
                  numbers.map((number) => (
                    <label key={number} className="rs-capsule">
                      <input
                        type="checkbox"
                        checked={called === number}
                        disabled={locked}
                        onChange={(event) => setCalled(event.target.checked ? number : "")}
                      />
                      {phoneText(number)}
                    </label>
                  ))
                ) : (
                  <span className="rs-error">No data found to display.</span>
                )}
              </div>
              <strong className="rs-section-title">Call Result</strong>
              <Checkbox
                label="I spoke with the patient"
                checked={spoke}
                disabled={locked}
                onChange={(event) => {
                  setSpoke(event.target.checked);
                  setProblem("");
                }}
              />
              {spoke ? (
                <LoadState loading={asked.isPending} error={asked.error}>
                  {questions.map((item) => (
                    <QuestionAnswer
                      key={keyOf(item)}
                      item={item}
                      value={answers[keyOf(item)] ?? ""}
                      disabled={locked || Boolean(item.answered)}
                      onChange={(value) => setAnswers((current) => ({ ...current, [keyOf(item)]: value }))}
                    />
                  ))}
                </LoadState>
              ) : (
                <div>
                  <div className="rs-call-results" role="radiogroup" aria-label="Call result">
                    {CALL_RESULTS.map((result, index) => (
                      <label key={result.label} className="cc-check">
                        <input
                          type="radio"
                          name="call-result"
                          checked={callResult === index}
                          disabled={locked}
                          onChange={() => chooseCallResult(index)}
                        />
                        <span>{result.label}</span>
                      </label>
                    ))}
                  </div>
                  {callResult !== null ? (
                    <NoteFields value={note} onChange={setNote} required errors={noteProblems} disabled={locked} />
                  ) : null}
                </div>
              )}
            </>
          ) : (
            <Products
              items={shownItems}
              quantities={quantities}
              prices={priceOf}
              disabled={locked}
              total={totalQty}
              onQuantity={(code, quantity) => setQuantities((current) => ({ ...current, [code]: quantity }))}
              onPrice={(code, patch) => setPrices((current) => ({ ...current, [code]: { ...priceOf(code), ...patch } }))}
              onRemove={(code) => setRemoved((current) => [...current, code])}
              onAdd={() => setAdding(true)}
            >
              <TextArea label="Comments" rows={2} value={comments} disabled={locked} onChange={(event) => setComments(event.target.value)} />
              <Checkbox label="The patient's address changed" checked={addressChanged} disabled={locked} onChange={(event) => setAddressChanged(event.target.checked)} />
              {addressChanged ? (
                <TextArea label="New Address" required rows={2} maxLength={300} value={newAddress} onChange={(event) => setNewAddress(event.target.value)} />
              ) : null}
              <Checkbox label="The patient's insurance changed" checked={insuranceChanged} disabled={locked} onChange={(event) => setInsuranceChanged(event.target.checked)} />
              {insuranceChanged ? (
                <TextArea label="Insurance Change" required rows={2} maxLength={500} value={insuranceNote} onChange={(event) => setInsuranceNote(event.target.value)} />
              ) : null}
              <p>
                <strong>Note: </strong>Eligibility date includes lead time specified on the campaign.
              </p>
            </Products>
          )}
          {problem ? (
            <p className="rs-error" role="alert">
              {problem}
            </p>
          ) : null}
        </div>
      </section>

      <div className="rs-footer">
        {!spoke && callResult !== null && step === 0 ? (
          <button type="button" className="cc-btn rs-btn-green" disabled={locked || busy} onClick={() => void saveNote()}>
            Save
          </button>
        ) : null}
        {spoke && step === 0 ? (
          <>
            <button type="button" className="cc-btn cc-btn-stroked" disabled={locked || busy} onClick={() => setClosing("not_now")}>
              Not Now
            </button>
            <button type="button" className="cc-btn cc-btn-stroked" disabled={locked || busy} onClick={() => setClosing("decline")}>
              Declined
            </button>
            <button type="button" className="cc-btn cc-btn-accent" disabled={locked || busy} onClick={next}>
              Next
            </button>
          </>
        ) : null}
        {spoke && step === 1 ? (
          <>
            <button type="button" className="cc-btn cc-btn-accent" disabled={locked || busy} onClick={() => setStep(0)}>
              Back
            </button>
            <button type="button" className="cc-btn cc-btn-accent" disabled={locked || busy} onClick={finish}>
              Finish
            </button>
          </>
        ) : null}
        {canChange ? (
          <button type="button" className="cc-btn cc-btn-stroked cc-btn-warn" disabled={frozen || busy} onClick={() => void cancelOrder()}>
            Cancel Order
          </button>
        ) : null}
      </div>

      {finishing ? (
        <FinishDialog
          busy={busy}
          programId={cycle.program_id}
          owner={owner}
          assignee={assignee}
          onOwner={setOwner}
          onAssignee={setAssignee}
          onClose={() => setFinishing(false)}
          onSave={(draft) => void record(draft)}
        />
      ) : null}
      {adding ? (
        <AddProductDialog
          busy={busy}
          taken={cycle.items.map((item) => item.code)}
          onClose={() => setAdding(false)}
          onAdd={async (code, label, quantity, manufacturer) => {
            setBusy(true);
            try {
              await addCycleItem(tenant.id, cycle.id, { code, label, quantity });
              setQuantities((current) => ({ ...current, [code]: quantity }));
              setPrices((current) => ({ ...current, [code]: draftOf(undefined, manufacturer) }));
              setRemoved((current) => current.filter((item) => item !== code));
              toast.success("Saved Successfully.");
              setAdding(false);
              await refresh();
            } catch (caught) {
              toast.error(messageOf(caught));
            } finally {
              setBusy(false);
            }
          }}
        />
      ) : null}
      {closing ? (
        <WorkflowChange
          kind={closing}
          busy={busy}
          onClose={() => setClosing(null)}
          onSave={async (day, reason) => {
            setBusy(true);
            try {
              if (closing === "not_now") await notNowCycle(tenant.id, cycle.id, day, reason);
              else await declineCycle(tenant.id, cycle.id, reason);
              toast.success("Saved Successfully.");
              setClosing(null);
              await refresh();
            } catch (caught) {
              toast.error(messageOf(caught));
            } finally {
              setBusy(false);
            }
          }}
        />
      ) : null}
    </div>
  );
}

/** One question with the old Yes / No / No Answer boxes, or a box for words or a number. */
function QuestionAnswer({
  item,
  value,
  disabled,
  onChange,
}: {
  item: AskedQuestion;
  value: string;
  disabled: boolean;
  onChange: (value: string) => void;
}) {
  const kind = item.question.kind ?? "yes_no";
  const options =
    kind === "yes_no"
      ? [
          { value: "yes", label: "Yes" },
          { value: "no", label: "No" },
          { value: NO_ANSWER, label: "No Answer" },
        ]
      : kind === "choice"
        ? (item.question.choices ?? []).map((choice) => ({ value: choice, label: choice }))
        : null;
  return (
    <div>
      <div className="rs-question">
        <strong>{item.question.text}</strong>
        {item.question.required !== false ? <span className="cc-required"> *</span> : null}
      </div>
      {options ? (
        <div className="rs-answers" role="group" aria-label={item.question.text}>
          {options.map((option) => (
            <Checkbox
              key={option.value}
              label={option.label}
              checked={value.toLowerCase() === option.value.toLowerCase()}
              disabled={disabled}
              onChange={(event) => onChange(event.target.checked ? option.value : "")}
            />
          ))}
        </div>
      ) : (
        <div className="rs-answers">
          <TextField
            label="Answer"
            type={kind === "number" ? "number" : "text"}
            value={value}
            disabled={disabled}
            onChange={(event) => onChange(event.target.value)}
          />
        </div>
      )}
    </div>
  );
}

/** The old Products step: one row per product of the order, with its price line. */
function Products({
  items,
  quantities,
  prices,
  disabled,
  total,
  onQuantity,
  onPrice,
  onRemove,
  onAdd,
  children,
}: {
  items: { code: string; label: string; quantity: number; max_quantity: number }[];
  quantities: Record<string, number>;
  prices: (code: string) => PriceDraft;
  disabled: boolean;
  total: number;
  onQuantity: (code: string, quantity: number) => void;
  onPrice: (code: string, patch: Partial<PriceDraft>) => void;
  onRemove: (code: string) => void;
  onAdd: () => void;
  children: ReactNode;
}) {
  return (
    <div>
      <div style={{ display: "flex", justifyContent: "flex-end", alignItems: "center", gap: 4 }}>
        <button type="button" className="cc-icon-button" aria-label="Add Product" title="Add Product" disabled={disabled} onClick={onAdd}>
          <CirclePlus size={22} aria-hidden />
        </button>
      </div>
      <div className="cc-grid-scroll">
        <table className="rs-table" aria-label="Products">
          <thead>
            <tr>
              <th>
                Qty <span className="cc-required">*</span>
              </th>
              <th>
                HCPCS <span className="cc-required">*</span>
              </th>
              <th>
                Product ID <span className="cc-required">*</span>
              </th>
              <th>Manufacturer</th>
              <th>Charge($)</th>
              <th>Allowed($)</th>
              <th>Reference #</th>
              <th>Special Price</th>
              <th>Self Pay</th>
              <th>Action</th>
            </tr>
          </thead>
          <tbody>
            {items.map((item) => {
              const price = prices(item.code);
              const money = (value: string) => value === "" || /^\d{0,7}(\.\d{0,2})?$/.test(value);
              return (
              <tr key={item.code}>
                <td>
                  <input
                    type="number"
                    min={0}
                    max={item.max_quantity}
                    aria-label={`Qty ${item.code}`}
                    title={`At most ${item.max_quantity}`}
                    value={quantities[item.code] ?? 0}
                    disabled={disabled}
                    onChange={(event) => onQuantity(item.code, Math.max(0, Number(event.target.value) || 0))}
                  />
                </td>
                <td>{item.code}</td>
                <td>{item.label}</td>
                <td>
                  <input
                    aria-label={`Manufacturer ${item.code}`}
                    maxLength={120}
                    value={price.manufacturer}
                    disabled={disabled}
                    onChange={(event) => onPrice(item.code, { manufacturer: event.target.value })}
                  />
                </td>
                <td>
                  <input
                    aria-label={`Charge ${item.code}`}
                    inputMode="decimal"
                    value={price.charge}
                    disabled={disabled}
                    onChange={(event) => money(event.target.value) && onPrice(item.code, { charge: event.target.value })}
                  />
                </td>
                <td>
                  <input
                    aria-label={`Allowed ${item.code}`}
                    inputMode="decimal"
                    value={price.allowed}
                    disabled={disabled}
                    onChange={(event) => money(event.target.value) && onPrice(item.code, { allowed: event.target.value })}
                  />
                </td>
                <td>
                  <input
                    aria-label={`Reference ${item.code}`}
                    maxLength={60}
                    value={price.reference}
                    disabled={disabled}
                    onChange={(event) => onPrice(item.code, { reference: event.target.value })}
                  />
                </td>
                <td>
                  <input
                    type="checkbox"
                    aria-label={`Special Price ${item.code}`}
                    checked={price.special_price}
                    disabled={disabled}
                    onChange={(event) => onPrice(item.code, { special_price: event.target.checked })}
                  />
                </td>
                <td>
                  <input
                    type="checkbox"
                    aria-label={`Self Pay ${item.code}`}
                    checked={price.self_pay}
                    disabled={disabled}
                    onChange={(event) => onPrice(item.code, { self_pay: event.target.checked })}
                  />
                </td>
                <td>
                  <button
                    type="button"
                    className="cc-icon-button"
                    aria-label={`Delete ${item.code}`}
                    disabled={disabled}
                    onClick={() => onRemove(item.code)}
                  >
                    <Trash2 size={16} aria-hidden />
                  </button>
                </td>
              </tr>
              );
            })}
          </tbody>
          <tfoot>
            <tr>
              <td>{total}</td>
              <td colSpan={9} />
            </tr>
          </tfoot>
        </table>
      </div>
      <div style={{ marginTop: 12 }}>{children}</div>
    </div>
  );
}

/** The old Workflow Status dialog that Finish opens: the order it makes, and a note. */
function FinishDialog({
  busy,
  programId,
  owner,
  assignee,
  onOwner,
  onAssignee,
  onClose,
  onSave,
}: {
  busy: boolean;
  programId: string;
  owner: string;
  assignee: string;
  onOwner: (userId: string) => void;
  onAssignee: (userId: string) => void;
  onClose: () => void;
  onSave: (note: NoteDraft) => void;
}) {
  const programs = usePrograms();
  const members = memberOptions(usePeople().members);
  const [note, setNote] = useState<NoteDraft>(emptyNote({ subject: "", description: "" }));
  return (
    <Dialog
      title="Workflow Status"
      width={900}
      onClose={onClose}
      actions={
        <button type="button" className="cc-btn rs-btn-green" disabled={busy} onClick={() => onSave(note)}>
          Save
        </button>
      }
    >
      <FormGrid>
        <TextField label="Order Type" value={programs.orderType(programId)} disabled readOnly />
        <SelectField label="Order Owner" placeholder="Select" options={members} value={owner} onChange={(event) => onOwner(event.target.value)} />
        <SelectField label="Assign To" placeholder="Select" options={members} value={assignee} onChange={(event) => onAssignee(event.target.value)} />
        <TextField label="Workflow Status" value="Pending" disabled readOnly hint="The draft order is made with this answer." />
      </FormGrid>
      <NoteFields value={note} onChange={setNote} />
    </Dialog>
  );
}

/** The old Add Product dialog: a product of the organization (by its HCPCS code) and a
 *  quantity. */
function AddProductDialog({
  busy,
  taken,
  onClose,
  onAdd,
}: {
  busy: boolean;
  taken: string[];
  onClose: () => void;
  onAdd: (code: string, label: string, quantity: number, manufacturer: string) => Promise<void>;
}) {
  const catalog = useCatalog();
  const [itemId, setItemId] = useState("");
  const [code, setCode] = useState("");
  const [quantity, setQuantity] = useState("1");
  const [problem, setProblem] = useState("");
  const products = catalog.rows.filter((item) => item.active && item.billing_code && !taken.includes(item.billing_code));
  const chosen = products.find((item) => item.id === itemId);
  const add = () => {
    const hcpcs = (chosen?.billing_code || code).trim().toUpperCase();
    const count = Number(quantity);
    if (!hcpcs) return setProblem("Product is Required");
    if (taken.includes(hcpcs)) return setProblem(`${hcpcs} is already a product of this order.`);
    if (!Number.isInteger(count) || count < 1 || count > 999) return setProblem("Qty is 1 to 999.");
    setProblem("");
    void onAdd(hcpcs, chosen ? chosen.code || chosen.name : "", count, chosen?.manufacturer ?? "");
  };
  return (
    <Dialog
      title="Add Product"
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn rs-btn-green" disabled={busy} onClick={add}>
            Add
          </button>
        </>
      }
    >
      <FormGrid>
        {products.length ? (
          <SelectField
            label="Product"
            required
            placeholder="Select"
            options={products.map((item) => ({ value: item.id, label: `${item.billing_code} - ${item.name}` }))}
            value={itemId}
            onChange={(event) => setItemId(event.target.value)}
          />
        ) : (
          <TextField label="HCPCS" required maxLength={20} value={code} onChange={(event) => setCode(event.target.value)} />
        )}
        <TextField label="Qty" required type="number" min={1} max={999} value={quantity} onChange={(event) => setQuantity(event.target.value)} />
      </FormGrid>
      {problem ? (
        <p className="rs-error" role="alert">
          {problem}
        </p>
      ) : null}
    </Dialog>
  );
}

/** Not now (ask again later) or declined, with the reason: the old workflow change. */
function WorkflowChange({
  kind,
  busy,
  onClose,
  onSave,
}: {
  kind: "not_now" | "decline";
  busy: boolean;
  onClose: () => void;
  onSave: (day: string, reason: string) => Promise<void>;
}) {
  const today = todayIso();
  const [day, setDay] = useState("");
  const [reason, setReason] = useState("");
  return (
    <Dialog
      title={kind === "not_now" ? "Not Now" : "Patient Declined"}
      onClose={onClose}
      actions={
        <>
          <button type="button" className="cc-btn cc-btn-stroked" onClick={onClose}>
            Cancel
          </button>
          <button type="button" className="cc-btn rs-btn-green" disabled={busy} onClick={() => void onSave(day, reason)}>
            Save
          </button>
        </>
      }
    >
      {kind === "not_now" ? (
        <DateField
          label="Contact Again On"
          min={addDaysIso(today, 1)}
          max={addDaysIso(today, 365)}
          value={day}
          hint="Left empty: after the program's days."
          onChange={(event) => setDay(event.target.value)}
        />
      ) : null}
      <TextArea label="Reason" rows={2} maxLength={500} value={reason} onChange={(event) => setReason(event.target.value)} />
    </Dialog>
  );
}
