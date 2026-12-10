import { useState } from "react";
import { Link } from "react-router";

import { useWorkspace } from "../../app/WorkspaceContext";
import { dateText, dateTimeText } from "../records/format";
import { useLoad, useSaver } from "../records/hooks";
import { Chip, DataTable, Fields, FormCard, PageHead, ReasonDialog, RowButton, ScreenNote, Section, SelectBox, States, TextBox, type Column } from "../records/kit";
import {
  acceptProposal,
  addCodingStarters,
  clearNarrative,
  dismissProposal,
  factNames,
  fetchClaimCoding,
  fetchCodingRules,
  fetchCodingSettings,
  fetchOrderCoding,
  MODE,
  previewCodingMode,
  PROPOSAL_STATUS,
  refreshClaimCoding,
  saveCodingMode,
  saveOrderFacts,
  type CodingFacts,
  type CodingLine,
  type CodingMode,
  type CodingProposal,
  type CodingRuleVersion,
  type CodingView,
  type FoundEquipment,
  type ModePreview,
} from "./codingApi";
import { billingNotes } from "./notes";

const NOTE_SOURCE: Record<string, string> = { accepted: "Accepted narrative", fee_schedule: "Fee schedule note", "": "" };
const YES_NO = [
  { value: "yes", label: "Yes" },
  { value: "no", label: "No" },
];

/* ---------- a line's proposals, shared by the claim and the order ---------- */

function ProposedNarrative({ line, max }: { line: CodingLine; max: number }) {
  const narrative = line.narrative;
  if (!narrative) return line.narrative_required ? <Chip tone="accent">Needed, no template applies</Chip> : <span className="ws-muted">None</span>;
  if (narrative.missing.length) return <span>Not recorded: {factNames(narrative.missing)}</span>;
  return (
    <span>
      <code>{narrative.text}</code> {narrative.too_long ? <Chip tone="accent">Over {max} characters</Chip> : null}
      <br />
      <span className="ws-muted">{narrative.reason}</span>
    </span>
  );
}

function ProposedModifiers({ line }: { line: CodingLine }) {
  if (!line.proposed_modifiers.length) return <span className="ws-muted">None</span>;
  return (
    <ul className="ws-plain-list">
      {line.proposed_modifiers.map((found) => (
        <li key={found.modifier}>
          <strong>{found.modifier}</strong> {found.source === "built_in" ? <Chip tone="quiet">Built in</Chip> : <Chip tone="quiet">Your rule</Chip>} {found.reason}
          {found.conflict ? <> <Chip tone="accent">{found.conflict}</Chip></> : null}
        </li>
      ))}
    </ul>
  );
}

function linesColumns(max: number, withNote: boolean): Column<CodingLine>[] {
  const columns: Column<CodingLine>[] = [
    { key: "number", label: "Line", align: "end", cell: (row) => row.number },
    { key: "code", label: "Code", head: true, cell: (row) => row.code },
    { key: "modifiers", label: "Modifiers now", cell: (row) => row.modifiers.join(", ") },
  ];
  if (withNote) {
    columns.push({
      key: "note",
      label: "Note sent today",
      cell: (row) => (row.note ? <span><code>{row.note}</code> <span className="ws-muted">{NOTE_SOURCE[row.note_source] ?? ""}</span></span> : <span className="ws-muted">None</span>),
    });
  }
  columns.push(
    { key: "narrative", label: "Proposed narrative", cell: (row) => <ProposedNarrative line={row} max={max} /> },
    { key: "proposed", label: "Proposed modifiers", cell: (row) => <ProposedModifiers line={row} /> },
    { key: "missing", label: "Facts not recorded", cell: (row) => (row.missing.length ? factNames(row.missing) : "") },
  );
  return columns;
}

/* ---------- on a claim ---------- */

/** A claim's narratives and modifier proposals. Hidden while the organization has them
 *  off and nothing was ever kept for the claim. Only a draft claim's lines change. */
export function ClaimCodingPanel({ claimId, onChanged }: { claimId: string; onChanged?: () => void }) {
  const { tenant } = useWorkspace();
  const saver = useSaver();
  const view = useLoad(() => fetchClaimCoding(tenant.id, claimId), [tenant.id, claimId]);
  const [dismissing, setDismissing] = useState<CodingProposal | null>(null);
  if (view.noAccess || !view.data) return null;
  if (view.data.mode === "off" && view.data.proposals.length === 0) return null;
  const found = view.data;
  const changed = (answer: CodingView) => {
    view.setData(answer);
    onChanged?.();
  };
  const open = found.proposals.filter((p) => p.status === "open");
  const decided = found.proposals.filter((p) => p.status !== "open");
  const lineNumber = (id: string) => found.lines.find((line) => line.line_id === id)?.number ?? "";
  const what = (row: CodingProposal) => (row.kind === "modifier" ? `Modifier ${row.modifier}` : row.narrative ? `Narrative "${row.narrative}"` : "Narrative");
  const openColumns: Column<CodingProposal>[] = [
    { key: "line", label: "Line", align: "end", cell: (row) => lineNumber(row.claim_line_id) },
    { key: "what", label: "Proposal", head: true, cell: what },
    { key: "why", label: "Why", cell: (row) => row.reason },
    { key: "version", label: "Rule version", align: "end", cell: (row) => row.rule_version ?? (row.source === "built_in" ? "Built in" : "") },
    {
      key: "state",
      label: "Can be accepted",
      cell: (row) => (row.complete ? <Chip tone="good">Yes</Chip> : <Chip tone="accent">{row.missing.length ? `Record: ${factNames(row.missing)}` : row.conflict || "No"}</Chip>),
    },
    {
      key: "act",
      label: "Actions",
      cell: (row) => (
        <span className="ws-actions">
          {found.editable && row.complete ? (
            <RowButton label={`Accept ${what(row)} on line ${lineNumber(row.claim_line_id)}`} disabled={saver.busy} onClick={() => void saver.run(() => acceptProposal(tenant.id, claimId, row.id), "Accepted. Scrub the claim again before it is made ready.", { after: changed })}>
              Accept
            </RowButton>
          ) : null}
          <RowButton label={`Set aside ${what(row)} on line ${lineNumber(row.claim_line_id)}`} disabled={saver.busy} onClick={() => setDismissing(row)}>
            Set aside
          </RowButton>
        </span>
      ),
    },
  ];
  const decidedColumns: Column<CodingProposal>[] = [
    { key: "line", label: "Line", align: "end", cell: (row) => lineNumber(row.claim_line_id) },
    { key: "what", label: "Proposal", head: true, cell: what },
    { key: "status", label: "Decision", cell: (row) => <Chip tone={row.status === "accepted" || row.status === "applied" ? "good" : "quiet"}>{PROPOSAL_STATUS[row.status] ?? row.status}</Chip> },
    { key: "when", label: "When", sort: (row) => row.decided_at ?? "", cell: (row) => dateTimeText(row.decided_at) },
    { key: "reason", label: "Reason given", cell: (row) => row.dismiss_reason },
  ];
  const accepted = found.lines.filter((line) => line.note_source === "accepted");
  return (
    <Section
      title="Narratives and modifiers"
      description={
        found.mode === "auto"
          ? "Complete proposals are applied to this claim while it is a draft. The rest wait for a person."
          : found.mode === "suggest"
            ? "Proposed from the order's recorded facts and your approved rules. Nothing changes until a person accepts."
            : "Switched off for your organization: these are the proposals kept while it was on."
      }
      actions={
        found.editable && found.mode !== "off" ? (
          <button type="button" className="button button-secondary" disabled={saver.busy} onClick={() => void saver.run(() => refreshClaimCoding(tenant.id, claimId), "Proposals made again.", { after: changed })}>
            Propose again
          </button>
        ) : null
      }
      pad={false}
    >
      <DataTable caption="What each line would be proposed" columns={linesColumns(found.max_note ?? 80, true)} rows={found.lines} rowKey={(row) => row.line_id} />
      {accepted.length && found.editable ? (
        <p className="ad-card-pad">
          {accepted.map((line) => (
            <span key={line.line_id} className="ws-actions">
              <RowButton label={`Take the accepted narrative off line ${line.number}`} disabled={saver.busy} onClick={() => void saver.run(() => clearNarrative(tenant.id, claimId, line.line_id), "Narrative taken off.", { after: changed })}>
                Take the narrative off line {line.number}
              </RowButton>
            </span>
          ))}
        </p>
      ) : null}
      <h3 className="ad-card-pad">Open proposals</h3>
      {open.length ? <DataTable caption="Open proposals" columns={openColumns} rows={open} rowKey={(row) => row.id} /> : <p className="ad-card-pad ws-muted">No open proposals.</p>}
      {decided.length ? (
        <>
          <h3 className="ad-card-pad">Decided</h3>
          <DataTable caption="Decided proposals" columns={decidedColumns} rows={decided} rowKey={(row) => row.id} />
        </>
      ) : null}
      {dismissing ? (
        <ReasonDialog
          title={`Set aside: ${what(dismissing)}`}
          intro="The line does not change. The reason is kept with the decision."
          submitLabel="Set aside"
          onCancel={() => setDismissing(null)}
          onSubmit={(reason) => {
            const target = dismissing;
            setDismissing(null);
            void saver.run(() => dismissProposal(tenant.id, claimId, target.id, reason), "Set aside.", { after: changed });
          }}
        />
      ) : null}
    </Section>
  );
}

/* ---------- on an order ---------- */

function FactsForm({ view, busy, onSave }: { view: CodingView; busy: boolean; onSave: (facts: CodingFacts) => void }) {
  const [facts, setFacts] = useState<CodingFacts>(view.facts);
  const set = (name: keyof CodingFacts) => (value: string) => setFacts((current) => ({ ...current, [name]: value || (name === "base_acquired_on" ? null : "") }));
  const use = (found: FoundEquipment) =>
    setFacts((current) => ({ ...current, base_code: found.code, base_serial: found.serial, base_acquired_on: found.delivered_on ?? null, base_acquired_period: "", base_source: "our_delivery" }));
  return (
    <>
      {view.found.length ? (
        <DataTable
          caption="Base equipment in the patient's history"
          rows={view.found}
          rowKey={(row) => `${row.order_id}-${row.code}-${row.serial}`}
          columns={[
            { key: "order", label: "Order", head: true, cell: (row) => <Link to={`/app/orders/${row.order_id}`}>{row.order_number}</Link> },
            { key: "code", label: "Code", cell: (row) => row.code },
            { key: "serial", label: "Serial", cell: (row) => row.serial },
            { key: "delivered", label: "Delivered", cell: (row) => dateText(row.delivered_on) },
            {
              key: "use",
              label: "Actions",
              cell: (row) => (
                <RowButton label={`Use ${row.code} from order ${row.order_number}`} onClick={() => use(row)}>
                  Use
                </RowButton>
              ),
            },
          ]}
        />
      ) : null}
      <FormCard title="Facts for narratives and modifiers" busy={busy} onSubmit={() => onSave(facts)} submitLabel="Save facts">
        <p className="ws-muted">Record only what the documents, the patient&apos;s history or the patient said. Leave a fact empty when it is not known: nothing is guessed.</p>
        <Fields>
          <SelectBox label="Situation" blank="Not known" value={facts.situation ?? ""} options={Object.entries(view.situations).map(([value, label]) => ({ value, label }))} onChange={set("situation")} />
          <TextBox label="Base equipment code" value={facts.base_code ?? ""} onChange={set("base_code")} hint="Such as the device the supplies are for." />
          <TextBox label="Base equipment serial" value={facts.base_serial ?? ""} onChange={set("base_serial")} />
          <TextBox label="Acquired on" type="date" value={facts.base_acquired_on ?? ""} onChange={set("base_acquired_on")} />
          <TextBox label="Acquired around" value={facts.base_acquired_period ?? ""} onChange={set("base_acquired_period")} hint="Only when the day is not known, as the source says it." />
          <SelectBox label="Where this came from" blank="Not known" value={facts.base_source ?? ""} options={Object.entries(view.sources).map(([value, label]) => ({ value, label }))} onChange={set("base_source")} />
          <SelectBox
            label="New or used"
            blank="Not known"
            value={facts.item_condition ?? ""}
            options={[
              { value: "new", label: "New" },
              { value: "used", label: "Used" },
            ]}
            onChange={set("item_condition")}
          />
          {Object.entries(view.fact_labels).map(([name, label]) => (
            <SelectBox key={name} label={label} blank="Not known" value={String(facts[name as keyof CodingFacts] ?? "")} options={YES_NO} onChange={set(name as keyof CodingFacts)} />
          ))}
        </Fields>
      </FormCard>
    </>
  );
}

/** An order's facts for its narratives and modifiers, and a preview of its items'
 *  proposals before any claim. Hidden while the organization has them off. */
export function OrderCodingPanel({ orderId }: { orderId: string }) {
  const { tenant } = useWorkspace();
  const saver = useSaver();
  const view = useLoad(() => fetchOrderCoding(tenant.id, orderId), [tenant.id, orderId]);
  const [version, setVersion] = useState(0);
  if (view.noAccess || !view.data || view.data.mode === "off") return null;
  const found = view.data;
  return (
    <Section title="Narratives and modifiers" description="A preview from this order's items: the payer's own templates and rules apply once a claim names it." pad={false}>
      <DataTable caption="Preview of the order's lines" columns={linesColumns(found.max_note ?? 80, false)} rows={found.lines} rowKey={(row) => row.line_id} />
      <div className="ad-card-pad">
        <FactsForm
          key={version}
          view={found}
          busy={saver.busy}
          onSave={(facts) =>
            void saver.run(() => saveOrderFacts(tenant.id, orderId, facts), "Facts saved.", {
              after: (answer) => {
                view.setData(answer);
                setVersion((count) => count + 1);
              },
            })
          }
        />
      </div>
    </Section>
  );
}

/* ---------- the organization's settings ---------- */

const RULE_STATE: Record<string, string> = { draft: "Draft", approved: "Approved", retired: "Retired" };

/** The switch (off, suggest, apply automatically) with a preview before saving, and the
 *  narrative templates and modifier rules with the starter drafts. */
export function CodingPage() {
  const { tenant } = useWorkspace();
  const saver = useSaver();
  const settings = useLoad(() => fetchCodingSettings(tenant.id), [tenant.id]);
  const rules = useLoad(() => fetchCodingRules(tenant.id), [tenant.id]);
  const [mode, setMode] = useState<CodingMode | "">("");
  const [preview, setPreview] = useState<ModePreview | null>(null);
  const columns: Column<CodingRuleVersion>[] = [
    { key: "kind", label: "Kind", head: true, cell: (row) => (row.kind === rules.data?.narrative_kind ? "Narrative templates" : "Modifier rules") },
    { key: "scope", label: "For", cell: (row) => [row.scope.code ? `Code ${row.scope.code}` : "", row.scope.payer_id ? `Payer ${row.scope.payer_id}` : ""].filter(Boolean).join(", ") || "Every code and payer" },
    { key: "version", label: "Version", align: "end", cell: (row) => row.version },
    { key: "state", label: "State", cell: (row) => <>{<Chip tone={row.state === "approved" ? "good" : "quiet"}>{RULE_STATE[row.state] ?? row.state}</Chip>} {row.needs_review ? <Chip tone="accent">Needs your review</Chip> : null}</> },
    { key: "name", label: "Name", cell: (row) => <Link to={`/app/rules/${row.id}`}>{row.name || "Open"}</Link> },
    { key: "approved", label: "Approved", cell: (row) => dateTimeText(row.approved_at) },
  ];
  return (
    <div className="ws-stack">
      <PageHead title="Narratives and modifiers" back={{ to: "/app/pricing", label: "Pricing" }} sub="Claim line narratives and modifier proposals, from recorded facts and your approved rules." />
      <ScreenNote book={billingNotes} id="narratives" />
      <States state={settings} what="The settings">
        {(found) => {
          const chosen = mode || found.mode;
          return (
            <FormCard
              title="Mode"
              busy={saver.busy}
              submitLabel="Save mode"
              onSubmit={() =>
                void saver.run(() => saveCodingMode(tenant.id, chosen as CodingMode), "Mode saved.", {
                  confirm:
                    chosen === "auto"
                      ? `Apply complete proposals automatically to draft claims?${preview && preview.mode === "auto" ? ` ${preview.would_change} of ${preview.draft_claims} draft claims would change now.` : ""}`
                      : undefined,
                  after: (answer) => {
                    settings.setData(answer);
                    setMode("");
                    setPreview(null);
                  },
                })
              }
            >
              <p className="ws-muted">
                Now: {MODE[found.mode] ?? found.mode}
                {found.updated_at ? `, since ${dateTimeText(found.updated_at)}` : ""}.
              </p>
              <SelectBox
                label="Mode"
                blank={null}
                value={chosen}
                options={Object.entries(found.modes).map(([value, label]) => ({ value, label }))}
                onChange={(value) => {
                  setMode(value as CodingMode);
                  setPreview(null);
                }}
              />
              <div className="ws-actions">
                <button type="button" className="button button-secondary" disabled={saver.busy} onClick={() => void saver.run(() => previewCodingMode(tenant.id, chosen as CodingMode), "", { after: setPreview })}>
                  Preview
                </button>
              </div>
              {preview ? (
                <p role="status">
                  {preview.mode === "auto"
                    ? `${preview.would_change} of ${preview.draft_claims} draft claims would change (${preview.lines} line${preview.lines === 1 ? "" : "s"}). Claims already sent never change.`
                    : `${preview.draft_claims} draft claims looked at. Nothing changes on its own in this mode.`}
                </p>
              ) : null}
            </FormCard>
          );
        }}
      </States>
      <Section
        title="Templates and modifier rules"
        description={
          <>
            Used only once your rule approver approves a version under <Link to="/app/rules">Rules</Link>. A template names facts in braces, such as {"{base_serial}"}.
          </>
        }
        actions={
          <button type="button" className="button button-secondary" disabled={saver.busy} onClick={() => void saver.run(() => addCodingStarters(tenant.id), "Starter drafts added.", { after: rules.setData })}>
            Add starter drafts
          </button>
        }
        pad={false}
      >
        <States state={rules} what="The rule sets">
          {(found) =>
            found.versions.length ? (
              <>
                <DataTable caption="Narrative and modifier rule sets" columns={columns} rows={found.versions} rowKey={(row) => row.id} />
                <p className="dt-foot">
                  Facts a template can use: {Object.keys(found.placeholders).map((name) => `{${name}}`).join(", ")}. A note holds {found.max_note} characters.
                </p>
              </>
            ) : (
              <p className="ad-card-pad ws-muted">No templates or modifier rules yet. Add the starter drafts to review them, or write your own under Rules.</p>
            )
          }
        </States>
      </Section>
    </div>
  );
}
